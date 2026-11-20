"""migs.slotpool: the build slots shared by every build on the machine (sizing, locking, the memory
guard and stagger, the job loop). Real flock on a temporary directory; no game data."""

import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from migs import slotpool
from migs.slotpool import Pool

GB = 2**30
SCRIPT = Path(slotpool.__file__)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    # a developer's own tuning must not change what these tests expect
    for name in ("MIGS_SLOTS", "MIGS_WORKER_MB", "MIGS_RAM_FRACTION", "MIGS_STAGGER_S", "MIGS_POOL"):
        monkeypatch.delenv(name, raising=False)


def _pool(tmp_path, size, **kw):
    kw.setdefault("stagger", 0)
    kw.setdefault("mem_available", lambda: None)       # no memory guard unless a test wants one
    return Pool(tmp_path / "slots", size, **kw)


def test_pool_size_is_the_cpus_cut_down_to_what_half_the_ram_holds():
    # 800 MB a worker, half the RAM: 16 GB holds 10, 8 GB holds 5, 4 GB holds 2
    assert slotpool.pool_size(cpus=8, ram=16 * GB) == 8        # the CPUs are the limit
    assert slotpool.pool_size(cpus=64, ram=16 * GB) == 10      # the RAM is: a many-thread, modest-RAM machine
    assert slotpool.pool_size(cpus=64, ram=8 * GB) == 5
    assert slotpool.pool_size(cpus=64, ram=GB) == 1            # never below one: slow, not stuck
    assert slotpool.pool_size(cpus=4, ram=None) == 4           # RAM unknown: the CPUs


def test_pool_size_overrides(monkeypatch):
    monkeypatch.setenv("MIGS_SLOTS", "3")
    assert slotpool.pool_size(cpus=64, ram=GB) == 3
    monkeypatch.setenv("MIGS_SLOTS", "0")
    assert slotpool.pool_size(cpus=64, ram=GB) == 1
    monkeypatch.delenv("MIGS_SLOTS")
    monkeypatch.setenv("MIGS_WORKER_MB", "400")                # half the RAM at 400 MB each
    assert slotpool.pool_size(cpus=64, ram=16 * GB) == 20


def test_meminfo_available():
    text = "MemTotal:       16165000 kB\nMemFree:         200000 kB\nMemAvailable:    4096000 kB\n"
    assert slotpool.meminfo_available_mb(text) == 4000
    assert slotpool.meminfo_available_mb("MemTotal: 1 kB\n") is None


def test_slots_are_taken_up_to_the_size_and_freed_by_release(tmp_path):
    pool = _pool(tmp_path, 2)
    a, b = pool.try_acquire(), pool.try_acquire()
    assert a and b and pool.held() == 2
    assert pool.try_acquire() is None
    with pytest.raises(TimeoutError):
        pool.acquire(timeout=0.2)
    a.release()
    assert pool.held() == 1
    c = pool.try_acquire()
    assert c is not None
    b.release(); c.release()
    assert pool.held() == 0


def test_memory_guard_waits_only_while_someone_else_holds_a_slot(tmp_path):
    pool = _pool(tmp_path, 2, mem_available=lambda: 0.0)       # no free memory at all
    first = pool.try_acquire()
    assert first is not None, "nothing else is running: always go ahead, or a small machine never builds"
    assert pool.try_acquire() is None and pool.waited_for_memory == 1
    first.release()
    ok = _pool(tmp_path, 2, mem_available=lambda: 1e9)         # plenty
    assert ok.try_acquire() is not None and ok.try_acquire() is not None


def test_stagger_spaces_admissions_out(tmp_path):
    pool = _pool(tmp_path, 3, stagger=60)
    first = pool.try_acquire()
    assert first is not None
    assert pool.try_acquire() is None                          # too soon after the first
    # another process's pool object reads the same `admit` file: the spacing is global
    assert _pool(tmp_path, 3, stagger=60).try_acquire() is None
    assert _pool(tmp_path, 3, stagger=0).try_acquire() is not None
    first.release()


def test_a_killed_holder_frees_its_slot(tmp_path):
    env = {**os.environ, "MIGS_POOL": str(tmp_path / "slots"), "MIGS_SLOTS": "1", "MIGS_STAGGER_S": "0"}
    holder = subprocess.Popen([sys.executable, "-I", str(SCRIPT), "run", "--", sys.executable, "-c",
                               "import time; time.sleep(60)"], env=env)
    try:
        pool = _pool(tmp_path, 1)
        end = time.monotonic() + 20
        while pool.held() == 0 and time.monotonic() < end:
            time.sleep(0.05)
        assert pool.held() == 1
        holder.send_signal(signal.SIGKILL)                     # no chance to clean up
        holder.wait()
        assert pool.held() == 0
        assert pool.try_acquire() is not None
    finally:
        holder.kill()
        holder.wait()


def test_run_passes_the_exit_status_and_two_processes_never_exceed_the_size(tmp_path):
    env = {**os.environ, "MIGS_POOL": str(tmp_path / "slots"), "MIGS_SLOTS": "2", "MIGS_STAGGER_S": "0"}
    assert subprocess.call([sys.executable, "-I", str(SCRIPT), "run", "--", sys.executable, "-c",
                            "raise SystemExit(3)"], env=env) == 3
    log = tmp_path / "log"
    # six commands each note when they start and end; with 2 slots no more than two overlap
    code = f"import time; open({str(log)!r}, 'a').write('+\\n'); time.sleep(0.4); open({str(log)!r}, 'a').write('-\\n')"
    procs = [subprocess.Popen([sys.executable, "-I", str(SCRIPT), "run", "--", sys.executable, "-c", code], env=env)
             for _ in range(6)]
    for p in procs:
        assert p.wait() == 0
    running = peak = 0
    for mark in log.read_text().split():
        running += 1 if mark == "+" else -1
        peak = max(peak, running)
    assert peak == 2


def test_run_jobs_returns_results_in_job_order_within_the_width(tmp_path):
    pool = _pool(tmp_path, 4)
    lock = threading.Lock()
    state = {"now": 0, "peak": 0}

    def work(n):
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        time.sleep(0.05)
        with lock:
            state["now"] -= 1
        return n * n

    finished = []
    with ThreadPoolExecutor(8) as ex:                          # wider than the slots: the slots decide
        futures = slotpool.run_jobs(work, list(range(10)), pool, ex, width=3,
                                    on_done=lambda n, i, f: finished.append(n))
    assert [f.result() for f in futures] == [n * n for n in range(10)]
    assert 1 < state["peak"] <= 3                              # the width, not the executor's 8 or the pool's 4
    assert finished == list(range(1, 11))
    assert pool.held() == 0                                    # every slot given back


def test_run_jobs_gives_a_slot_back_when_a_job_fails(tmp_path):
    pool = _pool(tmp_path, 1)

    def boom(n):
        raise ValueError(n)

    with ThreadPoolExecutor(2) as ex:
        futures = slotpool.run_jobs(boom, [1, 2], pool, ex)
    assert all(isinstance(f.exception(), ValueError) for f in futures)
    assert pool.held() == 0
