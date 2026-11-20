# SPDX-License-Identifier: GPL-3.0-or-later
"""A pool of build slots shared by every build running on this machine.

`just ntpmod` builds each variant in its own `ntpmod` process; each used to start cpus/2 workers,
so the workers, and their memory, grew with the variants (and, on a many-thread CPU, with the
threads). Now every song build (and the shared-set planning and the previews) takes one of N slots
first, whichever process it is in, so at most N run at once.

A slot is a file in a directory (default `build/cache/slots/`, made on demand), locked with
flock(2): the OS drops the lock when its holder dies, whatever the cause, so nothing is left to clean
up. Nobody holds one slot while waiting for another, so there is no deadlock.

N = min(logical CPUs, RAM x MIGS_RAM_FRACTION / MIGS_WORKER_MB), at least 1; MIGS_SLOTS forces it. On
Linux a song is also held back while free memory is short, unless nothing else is running (so the
build slows down rather than fails), and admissions are staggered (a starting worker hasn't
allocated its memory yet, so free memory would overstate what's left).

Standard library only, so `python3 -I src/migs/slotpool.py run -- CMD...` works from a recipe: it runs
CMD holding one slot (previews: docs/ninjatrackerplus.md, "Build scheduling")."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

WORKER_MB = 800            # a worker's high-water mark: MI1 song 167 peaks ~750 MB (2026-11-19, ps over the tree)
RAM_FRACTION = 0.5         # of physical RAM the workers may take; the rest is for the system
STAGGER_S = 1.0            # between two admissions anywhere: a new worker hasn't allocated yet
POLL_S = 0.1
DEFAULT_DIR = Path(__file__).resolve().parents[2] / "build" / "cache" / "slots"


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, ValueError):
        return default


def cpu_count() -> int:
    """Logical CPUs this process may use (3.13+: honours affinity)."""
    return (getattr(os, "process_cpu_count", os.cpu_count)() or 2)


def physical_ram() -> int | None:
    """Bytes of RAM (Linux, macOS), or None."""
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError, AttributeError):
        return None


def pool_size(cpus: int | None = None, ram: int | None = None) -> int:
    """How many songs may build at once on this machine: MIGS_SLOTS if set, else the CPUs, cut down
    to what MIGS_RAM_FRACTION of the RAM holds at MIGS_WORKER_MB each. Never below 1."""
    if forced := os.environ.get("MIGS_SLOTS"):
        try:
            return max(1, int(forced))
        except ValueError:
            pass
    cpus = cpus or cpu_count()
    ram = ram if ram is not None else physical_ram()
    if ram is None:
        return max(1, cpus)
    by_ram = int(ram * _env_float("MIGS_RAM_FRACTION", RAM_FRACTION) / (_env_float("MIGS_WORKER_MB", WORKER_MB) * 2**20))
    return max(1, min(cpus, by_ram))


def meminfo_available_mb(text: str) -> float | None:
    """MemAvailable of a /proc/meminfo text, in MB."""
    for line in text.splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 1024
    return None


def available_mb() -> float | None:
    """Free memory in MB where we can tell (Linux), else None: the memory guard is then off and
    only the slot count limits the build."""
    try:
        return meminfo_available_mb(Path("/proc/meminfo").read_text())
    except OSError:
        return None


def reserve_mb() -> float:
    """Memory kept for the rest of the system: 1 GB or a tenth of the RAM."""
    ram = physical_ram()
    return max(1024.0, ram / 2**20 / 10 if ram else 0)


class Slot:
    """One held slot; release() (or garbage collection, or the process ending) frees it."""

    def __init__(self, fd: int):
        self.fd = fd

    def release(self) -> None:
        if self.fd is not None:
            os.close(self.fd)                # closing drops the flock
            self.fd = None

    def __enter__(self) -> Slot:
        return self

    def __exit__(self, *exc) -> None:
        self.release()

    def __del__(self) -> None:
        try:
            self.release()
        except OSError:
            pass


class Pool:
    def __init__(self, directory: Path | str | None = None, size: int | None = None, *,
                 stagger: float | None = None, mem_available=None):
        self.dir = Path(directory or os.environ.get("MIGS_POOL") or DEFAULT_DIR)
        self.size = size or pool_size()
        self.stagger = _env_float("MIGS_STAGGER_S", STAGGER_S) if stagger is None else stagger
        self.mem_available = available_mb if mem_available is None else mem_available
        self.waited_for_memory = 0           # attempts held back by the memory guard (for the summary)

    def _open(self, name: str) -> int:
        self.dir.mkdir(parents=True, exist_ok=True)
        return os.open(self.dir / name, os.O_RDWR | os.O_CREAT, 0o644)

    def _lock(self, fd: int) -> bool:
        import fcntl
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def held(self) -> int:
        """How many slots are held right now, by anyone (a snapshot). A slot is held if we can't
        lock it ourselves. Probing locks a free slot for an instant, which can make another
        process's try_acquire miss it once; it just tries again a moment later."""
        n = 0
        for i in range(self.size):
            fd = self._open(f"slot{i}")
            if self._lock(fd):
                pass                         # it was free (and is again once the fd is closed)
            else:
                n += 1
            os.close(fd)
        return n

    def try_acquire(self, estimate_mb: float = WORKER_MB) -> Slot | None:
        """A slot if one is free and the memory guard and the stagger allow it now, else None.
        Never blocks. Order matters: lock a slot first, then ask _admit. Two processes asking at the
        same moment can't both take the same slot, and _admit's checks run only for the one that
        won (it gives the slot back if the answer is no)."""
        for i in range(self.size):
            fd = self._open(f"slot{i}")
            if not self._lock(fd):
                os.close(fd)                 # someone else's: try the next
                continue
            if self._admit(estimate_mb):
                return Slot(fd)
            os.close(fd)                     # a free slot, but not now: don't scan the rest, they'd say the same
            return None
        return None

    def _admit(self, estimate_mb: float) -> bool:
        """Whether a build may start now, with a slot of ours already locked.

        1. Memory guard (Linux): if free memory minus the reserve is less than one worker's
           estimate, wait, but only while someone else holds a slot (held() > 1: ours is one).
           With nothing else running there is nothing to wait for, so we always go ahead: a small
           machine builds one song at a time rather than never.
        2. Stagger: at most one admission per `stagger` seconds across all processes. A worker
           admitted a moment ago hasn't allocated its memory, so (1) can't see it yet; spacing
           admissions out lets its memory show up in MemAvailable before the next is judged. The time
           of the last admission is kept in the file `admit`, under its own lock so two processes
           can't both pass the check (if the lock is busy, another is admitting this instant: no)."""
        avail = self.mem_available()
        if avail is not None and avail - reserve_mb() < estimate_mb and self.held() > 1:
            self.waited_for_memory += 1
            return False
        if self.stagger <= 0:
            return True
        fd = self._open("admit")
        try:
            if not self._lock(fd):
                return False
            raw = os.pread(fd, 32, 0)
            last = float(raw) if raw.strip() else 0.0
            now = time.time()
            if 0 <= now - last < self.stagger:
                return False
            os.ftruncate(fd, 0)
            os.pwrite(fd, repr(now).encode(), 0)
            return True
        except ValueError:                   # a garbled timestamp (a killed writer): treat as long ago
            return True
        finally:
            os.close(fd)                     # also drops the admit lock

    def acquire(self, estimate_mb: float = WORKER_MB, timeout: float | None = None) -> Slot:
        """Wait for a slot (polling: flock can't wait for any one of several files)."""
        end = None if timeout is None else time.monotonic() + timeout
        while (slot := self.try_acquire(estimate_mb)) is None:
            if end is not None and time.monotonic() >= end:
                raise TimeoutError("no free slot")
            time.sleep(POLL_S)
        return slot


COSTS_DIR = DEFAULT_DIR.parent / "songtimes"


def read_costs(path: Path) -> dict[str, float]:
    """Seconds each job took in the last build recorded at `path` (job key -> seconds); {} if none or
    unreadable. A cost is only a hint for the order, so a damaged file is not an error."""
    try:
        return {str(k): float(v) for k, v in json.loads(Path(path).read_text()).items()}
    except (OSError, ValueError, AttributeError):
        return {}


def write_costs(path: Path, costs: dict[str, float]) -> None:
    """Merge `costs` into the file at `path` (jobs not in `costs` keep their old figure: a build of
    two songs doesn't forget the others). Written to a temporary file and renamed, so a reader never
    sees half a file. One writer per file in practice (a game's variant), so no lock."""
    path = Path(path)
    merged = {**read_costs(path), **{str(k): round(v, 1) for k, v in costs.items()}}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(merged, indent=0, sort_keys=True) + "\n")
    os.replace(tmp, path)


def longest_first(keys: list[str], costs: dict[str, float]) -> list[int]:
    """The indexes of `keys`, slowest first by `costs`. A job with no recorded cost goes first (it
    might be the slowest, and starting it late is what makes a tail), ties keep their order. Putting
    the long jobs first makes the build finish when the last long job does, instead of a long one
    starting late and running alone."""
    return sorted(range(len(keys)), key=lambda i: -costs.get(keys[i], float("inf")))


def run_jobs(fn, jobs: list, pool: Pool, executor, *, width: int | None = None, on_done=None,
             order: list[int] | None = None, seconds: dict[int, float] | None = None) -> list:
    """fn(job) for every job in `executor`, a slot taken before each submit and released when it is
    done; at most `width` at once from here (default: the pool's size). Returns the futures in job
    order; on_done(count, job_index, future) is called as each finishes. A job's exception is its
    future's: the caller decides what it means. `order` is the order to start them in (job indexes;
    default job order: see longest_first); the results still come back in job order. `seconds`, if
    given, is filled with how long each job took, submit to done (a job index -> seconds).

    The slot is taken here, in the parent, before submitting, not inside the worker: a worker that
    waited for its slot would sit idle holding its memory (and with `fork` all of them would exist at
    once). The loop alternates two things on one thread, so progress can be reported while waiting:
    submit while slots are free, then wait up to POLL_S for any job to finish."""
    from concurrent.futures import FIRST_COMPLETED, wait
    width = width or pool.size
    pending = deque(range(len(jobs)) if order is None else order)
    started: dict[object, float] = {}
    futures: dict[int, object] = {}
    index: dict[object, int] = {}           # future -> job index, for on_done
    live: set = set()
    finished = 0
    while pending or live:
        while pending and len(live) < width:
            slot = pool.try_acquire()
            if slot is None:
                break                        # none free (or not yet allowed): look again after the wait
            i = pending.popleft()
            try:
                f = executor.submit(fn, jobs[i])
            except BaseException:
                slot.release()
                raise
            # the done-callback runs in the executor's thread, when the job ends, however it ends
            f.add_done_callback(lambda _f, s=slot: s.release())
            futures[i], index[f] = f, i
            started[f] = time.monotonic()
            live.add(f)
        if live:
            done, live = wait(live, timeout=POLL_S, return_when=FIRST_COMPLETED)
        else:
            done = set()
            time.sleep(POLL_S)               # nothing of ours is running: other builds hold the slots
        for f in done:
            finished += 1
            if seconds is not None:
                seconds[index[f]] = time.monotonic() - started[f]
            if on_done:
                on_done(finished, index[f], f)
    return [futures[i] for i in range(len(jobs))]


def main(argv: list[str] | None = None) -> int:
    """`slotpool.py run -- CMD...`: run CMD holding a slot. `slotpool.py size`: print the pool's size."""
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["size"]:
        print(pool_size())
        return 0
    if argv[:1] != ["run"]:
        print(main.__doc__, file=sys.stderr)
        return 2
    cmd = argv[1:]
    if cmd[:1] == ["--"]:
        cmd = cmd[1:]
    if not cmd:
        print(main.__doc__, file=sys.stderr)
        return 2
    # CMD here is a light step (a preview render), not a song build: no stagger (nothing to ramp up) and
    # no memory guard (estimate 0); it still waits for a slot, so it can't pile on the songs building
    with Pool(stagger=0).acquire(estimate_mb=0):
        child = subprocess.Popen(cmd)

        # If we are told to stop, tell CMD too and keep the slot until it has ended: a CMD left
        # running after its wrapper died would work without a slot, outside the limit
        def forward(signum, _frame):
            child.send_signal(signum)
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, forward)
        rc = child.wait()
    # a command killed by a signal gives -N: report it as a shell does (128 + N), not as sys.exit(-N)'s 256 - N
    return 128 - rc if rc < 0 else rc


if __name__ == "__main__":
    sys.exit(main())
