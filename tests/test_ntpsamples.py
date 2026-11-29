from pathlib import Path
# SPDX-License-Identifier: GPL-3.0-or-later
"""NinjaTrackerPlus samples (ntpsamples): tuning, loops and their metrics, one-shots, drums,
lengths, DOC block rules and loop planning."""

import numpy as np
import pytest

from migs import audio, munt
from migs import ntpsamples as smp
from ntp_fixtures import MAKE_TABLES, decaying_tone, looped_melodic, synthetic_tables, wobbly_loop


@pytest.mark.skipif(not MAKE_TABLES.exists(), reason="run `just fetch-ntp`")
def test_period_tables_have_16_finetunes_of_72_notes():
    t = smp.period_tables(MAKE_TABLES)
    assert sorted(t) == list(range(-8, 8))
    assert all(len(v) == 72 for v in t.values())
    assert t[0][:2] == [1712, 1616] and t[0][24] == 428          # C-2 = 428 on finetune 0
    assert t[1][0] > t[0][0] > t[-1][0] or t[-1][0] > t[0][0]     # finetunes shift periods


def test_ntp_doc_blocks_follow_the_converters_rules():
    shot = smp.ModSample("s", np.zeros(1014))                      # + 8 stopper bytes -> 1 KB
    assert shot.ntp_blocks() == [1024]
    ideal = smp.ModSample("i", np.zeros(1024))                     # ideal size: no stoppers
    assert ideal.ntp_blocks() == [1024]
    looped = smp.ModSample("l", np.zeros(2552), loop_start=2040, loop_len=512)
    assert looped.ntp_blocks() == [2048, 512]                    # header 2040+8, loop ideal


def test_loop_is_exactly_periodic_and_the_attack_flows_into_it():
    sr = munt.SR
    t = np.arange(sr) / sr
    # a chorused tone: two slightly detuned partials, so raw cycles drift (what made loops buzz)
    x = np.sin(2 * np.pi * 220 * t) + 0.5 * np.sin(2 * np.pi * 221.3 * t + 1) + 0.3 * np.sin(2 * np.pi * 660 * t)
    period, k, loop_bytes, attack_bytes = sr / 220, 8, 512, 2040
    rate = loop_bytes * 220 / k
    attack, loop, _, _ = smp.attack_and_loop(x, 100, period, rate, k, attack_bytes, loop_bytes)
    assert len(attack) == attack_bytes and len(loop) == loop_bytes
    P = np.abs(np.fft.rfft(loop)) ** 2
    P[0] = 0
    assert P[k::k].sum() / P.sum() > 0.999                    # only harmonics of the k-cycle loop
    step = np.median(np.abs(np.diff(loop)))
    assert abs(loop[0] - loop[-1]) < 3 * step                 # loop seam
    assert abs(loop[0] - attack[-1]) < 3 * step               # attack -> loop seam
    # loop starts at a rising zero crossing with loop[0] == 0, so the NTP converter's
    # "rotate to the sample nearest zero" is a no-op and the header stays 2040 B
    assert loop[0] == 0.0 and loop[-1] < 0 and loop[1] >= 0
    assert abs(loop[0] - (loop[-1] + loop[1]) / 2) < 0.5 * step  # no step forced at the start


def test_drum_rate_follows_bandwidth():
    sr = munt.SR
    rng = np.random.default_rng(0)
    n = int(0.05 * sr)
    hat = rng.standard_normal(n) * np.exp(-np.arange(n) / (0.01 * sr))
    hat = np.diff(hat, prepend=0)                               # high-passed noise burst
    kick = np.sin(2 * np.pi * 60 * np.arange(sr) / sr) * np.exp(-np.arange(sr) / (0.3 * sr))
    assert smp.drum_rate(hat, 1016, 6000, 26000) > 20000
    assert smp.drum_rate(kick, 2040, 6000, 26000) == 6000
    long_noise = np.diff(rng.standard_normal(sr), prepend=0)   # can't fit: trade, but at most half
    assert 13000 <= smp.drum_rate(long_noise, 2040, 6000, 26000) < 26000


def test_raw_loop_keeps_chorus_and_has_a_continuous_seam():
    sr = munt.SR
    t = np.arange(3 * sr) / sr
    x = np.sin(2 * np.pi * 220 * t) + 0.6 * np.sin(2 * np.pi * 221.5 * t)   # 1.5 Hz beating
    period, k, out = sr / 220, 110, 8192                                       # 0.5 s of cycles
    loop = smp.raw_loop(x, 0.5 * sr, period, k, out)
    env = np.abs(loop)
    blocks = env[: out // 8 * 8].reshape(8, -1).max(axis=1)
    assert blocks.max() / blocks.min() > 1.3                       # beating kept, not averaged away
    step = np.median(np.abs(np.diff(loop)))
    assert abs(loop[0] - loop[-1]) < 4 * step                      # end flows into the start


def test_steadiness_separates_sustained_from_decaying():
    sr = munt.SR
    t = np.arange(int(2.6 * sr)) / sr
    a, off = int(0.1 * sr), int(2.1 * sr)
    organ = audio.rms_envelope(np.sin(2 * np.pi * 220 * t))
    bell = audio.rms_envelope(np.sin(2 * np.pi * 220 * t) * np.exp(-t / 0.4))
    assert smp.is_steady(organ, a, off, 0.4) and not smp.is_steady(bell, a, off, 0.4)


def test_a_sound_silent_before_its_sustain_is_not_steady():
    """A dry render's short hit is digital silence through the sustain window: a flat line at
    the log's floor, which the trend alone read as steady (MI160's Xylophone, dry_render)."""
    sr = munt.SR
    t = np.arange(int(2.6 * sr)) / sr
    a, off = int(0.1 * sr), int(2.1 * sr)
    hit = np.sin(2 * np.pi * 220 * t) * np.exp(-t / 0.03) * (t < 0.3)
    assert not smp.is_steady(audio.rms_envelope(hit), a, off, 0.4)


def test_smooth_matches_the_direct_moving_average():
    rng = np.random.default_rng(3)
    for length, n in ((1000, 7), (1000, 8), (5000, 801)):
        x = rng.standard_normal(length)
        k = np.ones(n)
        ref = np.convolve(x, k, "same") / np.convolve(np.ones(length), k, "same")
        assert np.allclose(smp.smooth(x, n), ref, atol=1e-12)


def test_vectorized_tuning_search_matches_the_scan():
    import math
    tables = {ft: [int(1712 * 2 ** (-(n + ft / 8) / 12)) for n in range(72)] for ft in (0, 1, -1, 2, -2)}
    def scan(freq, L, key0, lo_k, hi_k):
        best = None
        for k in range(max(1, math.ceil(L * freq / 22000)), math.floor(L * freq / 9000) + 1):
            rate = L * freq / k
            for ft, per in tables.items():
                for n in range(72):
                    if n + lo_k - key0 < 0 or n + hi_k - key0 >= 72:
                        continue
                    err = 1200 * math.log2((smp.PAL / per[n]) / rate)
                    # every key the sample plays, at its own period
                    rms = math.sqrt(sum((1200 * math.log2(smp.PAL / per[n + key - key0] / rate) - 100 * (key - key0)) ** 2
                                        for key in range(lo_k, hi_k + 1)) / (hi_k - lo_k + 1))
                    if best is None or rms < best[0] - 1e-9:
                        best = (rms, err, k, rate, n, ft)
        return best[1:]
    for freq, L, key0, lo_k, hi_k in ((261.6, 512, 60, 48, 84), (65.4, 16384, 36, 30, 47), (1046.5, 2048, 84, 70, 96)):
        a, b = scan(freq, L, key0, lo_k, hi_k), smp.best_tuning(freq, tables, 9000, 22000, L, key0, lo_k, hi_k)
        assert a[1:] == b[1:] and abs(a[0] - b[0]) < 1e-9


def _played_cents(tables, rate, base, ft, key0, keys):
    """Cents off each key, played from a sample at `rate` tuned to `base` + `ft` for key0."""
    return [1200 * np.log2(smp.PAL / tables[ft][base + k - key0] / rate) - 100 * (k - key0) for k in keys]


@pytest.mark.skipif(not MAKE_TABLES.exists(), reason="run `just fetch-ntp`")
def test_tuning_holds_over_the_keys_a_sample_plays():
    # MI2 177's ReggaeBass: sampled at key 38, played to key 72. Exact at a base note high in
    # the table (whole-number periods: up to 50 cents uneven there), its other notes were
    # 25-35 cents flat; tuned over its keys they stay close
    tables = smp.period_tables(MAKE_TABLES)
    freq = 440 * 2 ** ((38 - 69) / 12)
    err, k, rate, base, ft = smp.best_tuning(freq, tables, 9000, 22000, 512, 38, 29, 72, whole_cycles=True)
    cents = np.abs(_played_cents(tables, rate, base, ft, 38, range(29, 61)))
    assert np.median(cents) < 5 and cents.max() < 12           # below the table's top octave


@pytest.mark.skipif(not MAKE_TABLES.exists(), reason="run `just fetch-ntp`")
def test_one_shot_tuning_centres_its_keys():
    tables = smp.period_tables(MAKE_TABLES)
    shot = smp.one_shot_tuning(0.5, 22000, 64, tables, 60, 48, 72, 9000)
    r, _, base, ft = shot
    cents = _played_cents(tables, r, base, ft, 60, range(48, 73))
    assert abs(np.mean(cents)) < 2 and np.median(np.abs(cents)) < 5 and np.max(np.abs(cents)) < 15



def test_long_loops_take_the_highest_rate_that_is_in_tune():
    """A 16384 B loop has hundreds of cycle counts; the closest tuning lands anywhere in the
    window, the in-tune one with the fewest cycles is the highest rate."""
    tables = {ft: [int(1712 * 2 ** (-(n + ft / 8) / 12)) for n in range(72)] for ft in range(-8, 8)}
    closest = smp.best_tuning(523.25, tables, 9000, 22000, 16384, 72, 72, 81)
    # in tune over the keys it plays (RMS): whole-number periods leave none of them within 1 cent
    high = smp.best_tuning(523.25, tables, 9000, 22000, 16384, 72, 72, 81, high_within_cents=5.0)
    _, _, rate, base, ft = high
    cents = _played_cents(tables, rate, base, ft, 72, range(72, 82))
    assert np.sqrt(np.mean(np.square(cents))) <= 5.0 and high[2] > 20000 > closest[2]
    nothing = smp.best_tuning(523.25, tables, 9000, 22000, 16384, 72, 72, 81, high_within_cents=0.0)
    assert nothing == closest                                    # none that close: the closest


def test_a_raw_loop_size_that_no_rate_tunes_is_no_fit_not_an_error():
    """A low two-period cycle (Pipe Organ Lo2 sampled at 37 in the even-zone trial: 34.4 Hz)
    can leave no whole number of periods for a raw loop size inside its rate window;
    best_tuning raises there, and the size must just not be offered."""
    tables = {ft: [int(1712 * 2 ** (-(n + ft / 8) / 12)) for n in range(72)] for ft in range(-8, 8)}
    f = 34.4
    src = smp._Source(np.zeros(4 * smp.SR), 0, 2 * smp.SR, np.zeros(400), smp.SR / f, (36, 38), 2)
    cfg = {"loop_bytes": 512, "min_rate": 20000, "max_rate": 20500, "loop_construction": "eprime"}
    m = {"key": 37, "ntp_rate": 512 * f}                      # the short loop: 1 cycle at 17613 Hz
    with pytest.raises(ValueError):                           # 2048 B: 3.44-3.52 cycles, no whole one
        smp.best_tuning(f, tables, 20000, 20500, 2048, 37, 36, 38, high_within_cents=1.0)
    assert smp._raw_tuning(m, src, cfg, tables, 2048, 1016, 0.4) is None


@pytest.mark.parametrize("rate", [14903.0, 18000.0, 21770.0])
def test_raw_loop_joins_its_attack_in_phase(rate):
    """The attack ends wherever attack_bytes / rate falls in the cycle; it moves into phase
    with the loop instead of crossfading half a cycle off (a level dip every note)."""
    SR = smp.SR
    f0, t = 523.25, np.arange(int(2.0 * SR)) / SR
    tone = sum(np.sin(2 * np.pi * h * f0 * t + h) / h for h in (1, 2, 3))
    x = np.concatenate([np.zeros(2000), tone * 0.5])
    per = SR / f0
    k = round(16384 * f0 / rate)
    att, loop, _, _ = smp.attack_and_loop(x, 2000, per, 16384 * f0 / k, k, 2040, 16384, raw=True)
    c = 16384 / k                                                     # samples per cycle
    seg = np.concatenate([att[-int(8 * c):], loop[:int(4 * c)]])
    lv = [np.sqrt(np.mean(seg[int(i * c):int((i + 1) * c)] ** 2)) for i in range(11)]   # one cycle each
    assert 20 * np.log10(min(lv) / max(lv)) > -0.5

def test_floor_time_finds_the_8bit_floor():
    x = np.concatenate([np.zeros(100), decaying_tone(660, 2.0, 150.0)])     # 150 dB/s: -38.5 dB at ~0.26 s
    t = smp.floor_time(x, 100, len(x))
    assert 0.2 < t < 0.3
    slow = np.concatenate([np.zeros(100), decaying_tone(660, 2.0, 8.0)])     # bass-like: never gets there
    assert smp.floor_time(slow, 100, len(slow)) > 1.9


def test_drum_end_cuts_junk_after_the_decay():
    # a snare-like hit: a clean 0.1 s decay to ~-20 dB that stops abruptly, then 0.4 s of junk
    # hovering around the 8-bit floor (1.5 LSB = -38.5 dB) with bursts just above it
    sr = munt.SR
    rng = np.random.default_rng(1)
    n = int(0.1 * sr)
    hit = rng.standard_normal(n) * np.exp(-np.arange(n) / (0.04 * sr))
    junk = rng.standard_normal(int(0.4 * sr)) * (1.2 / 127) * np.max(np.abs(hit))   # 1.2 LSB RMS
    junk[int(0.2 * sr):int(0.22 * sr)] *= 1.6                     # a 1.9 LSB burst: above the floor
    x = np.concatenate([np.zeros(100), hit, junk])
    assert smp.floor_time(x, 100, len(x)) > 0.3                    # last crossing: keeps the junk
    assert smp.drum_end(x, 100, len(x)) < 0.12                     # ends with the decay
    # a smooth decay through the floor ends at the floor, as floor_time does
    y = np.concatenate([np.zeros(100), decaying_tone(660, 2.0, 150.0)])
    assert abs(smp.drum_end(y, 100, len(y)) - smp.floor_time(y, 100, len(y))) < 0.01


def test_one_shot_when_the_whole_sound_fits_the_attack_and_loop_budget():
    tables = synthetic_tables()
    # 0.21 s at ~9.6 kHz = 2 KB: fits the 10 pages of a 2040 B attack + 512 B loop
    shot = smp.one_shot_tuning(0.21, 9644.0, 10, tables, 76, 72, 84, 9000)
    assert shot is not None
    rate, nbytes, note, ft = shot
    assert nbytes <= 2048 - smp.STOPPER and rate <= 9644.0 and rate >= 9644.0 * 0.9
    cents = _played_cents(tables, rate, note, ft, 76, range(72, 85))
    assert abs(np.mean(cents)) < 1e-6                                     # centred on its keys
    # a 1.6 s decay would need far more than the budget at any acceptable rate
    assert smp.one_shot_tuning(1.6, 16744.0, 10, tables, 48, 40, 60, 9000) is None


def test_tremolo_metric_sees_a_level_drift_across_the_loop():
    assert smp.loop_tremolo_db(np.tile(np.sin(2 * np.pi * np.arange(60) / 60), 17), 17) < 0.01
    assert smp.loop_tremolo_db(wobbly_loop(), 17) > 2.0


def test_raw_loop_gate():
    cfg = {"raw_loop_slow_hz": 2.0, "raw_loop_max_tremolo_db": 1.0, "raw_loop_max_buzz_db": -50.0}
    lp = wobbly_loop()                                    # 1020 points
    assert not smp.raw_loop_ok(lp, 17, 15700.0, cfg)        # repeats at ~15 Hz: an added tremolo
    assert smp.raw_loop_ok(lp, 17, 1500.0, cfg)             # repeats at ~1.5 Hz: the sound's own wobble
    clean = np.tile(np.sin(2 * np.pi * np.arange(60) / 60), 17)
    assert smp.raw_loop_ok(clean, 17, 15700.0, cfg)         # fast but exactly periodic


def test_loop_problems_flags_a_tremolo_loop_in_a_sample_set():
    cfg = {"raw_loop_slow_hz": 2.0, "raw_loop_max_tremolo_db": 1.0, "raw_loop_max_buzz_db": -50.0}
    lp = wobbly_loop()
    s = smp.ModSample("Elec Organ", np.concatenate([np.zeros(1016), lp / np.max(np.abs(lp))]),
                     loop_start=1016, loop_len=len(lp))
    s.cycles, s.rate = 17, 15700.0
    assert smp.loop_problems([s], cfg) and "tremolo" in smp.loop_problems([s], cfg)[0]
    s.rate = 1500.0
    assert smp.loop_problems([s], cfg) == []


def test_loop_construction_defaults_to_eprime_and_rejects_unknown_names():
    assert smp.loop_construction({}) == "eprime"
    assert smp.loop_construction({"loop_construction": "averaged"}) == "averaged"
    with pytest.raises(ValueError, match="loop_construction"):
        smp.loop_construction({"loop_construction": "eprim"})


def test_sustain_contour_does_not_droop_into_the_release():
    # a steady note held 2 s, then a fast release: smoothing over the release pulled the last
    # 0.4 s of the contour down, and envelopes hold their last value for longer notes
    sr = munt.SR
    env = np.concatenate([np.ones(2 * sr), np.exp(-np.arange(sr) / (0.05 * sr))])
    c = smp.sustain_contour(env, 2 * sr, 0.8)
    assert 20 * np.log10(c[int(1.95 * sr)]) > -0.1
    old = np.exp(smp.smooth(np.log(np.maximum(env, 1e-6)), int(0.8 * sr)))
    assert 20 * np.log10(old[int(1.95 * sr)]) < -10                 # the old droop


def test_forget_renders_drops_the_in_process_renders():
    """A build worker forgets its renders after each song (or holds every song's: MI2 grew
    past 1 GB a worker); the next use reads them again, the same values."""
    class Fake(tuple):
        calls = 0

        def render(self, **kw):
            Fake.calls += 1
            return np.full(10, 0.5)

    m = Fake()
    smp.forget_renders()
    a = smp.cached_render(m, 1, 60, 0.5)
    smp._peak(a)
    assert smp.cached_render(m, 1, 60, 0.5) is a and Fake.calls == 1 and smp._PEAKS
    smp.forget_renders()
    assert not smp._PEAKS
    b = smp.cached_render(m, 1, 60, 0.5)
    assert Fake.calls == 2 and b is not a and np.array_equal(a, b) and not b.flags.writeable


def test_a_planned_rate_with_no_whole_cycle_tuning_falls_back_to_the_config_window():
    """The pitch plan's rate assumes the sampled key's nominal pitch. Fate of Atlantis's
    Triangle measures 58 cents sharp: no whole number of periods divides 512 B within +-3 %
    of it, so the build tunes it in the config's whole window instead."""
    from types import SimpleNamespace
    tables = synthetic_tables()
    cfg = {"loop_bytes": 512, "attack_bytes": 1024, "min_rate": 8000, "max_rate": 26000}
    src = SimpleNamespace(freq=361.33, keys=(54, 70))
    m = {"name": "Triangle", "key": 65, "ntp_rate": 11175.3}
    with pytest.raises(ValueError, match="no tuning"):
        smp.best_tuning(src.freq, tables, *smp.rate_window(m, cfg, 512), 512, 65, 54, 70, whole_cycles=True)
    loop_bytes, (err, k, rate, _, _) = smp._tune_loop(m, src, cfg, tables, False, 1.0, True)
    assert loop_bytes == 512 and 512 % k == 0 and 8000 <= rate <= 26000 and rate == pytest.approx(512 * 361.33 / k)
    with pytest.raises(ValueError):                    # unplanned: the config window already failed
        smp._tune_loop({"name": "X", "key": 65}, src, {**cfg, "min_rate": 11200, "max_rate": 11300},
                       tables, False, 1.0, True)


def _steady(name, raw_ok=(8192, 16384), max_loop=16384):
    return looped_melodic(name, steady=True, max_loop=max_loop, raw_ok=raw_ok)


def test_valued_loop_planner_grows_what_measures_better_per_page():
    """loop_budget = "docsim2": a loop grows only where its measured score improves, and the
    best gain per page (weighted by held time) goes first."""
    organ, horn, flat = _steady("organ"), _steady("horn"), _steady("flat")
    marimba = looped_melodic("marimba")
    samples = [organ, horn, flat, marimba]
    scores = {0: {512: -20.0, 8192: -21.0, 16384: -26.0},     # 16 KB is what helps (8 KB barely)
              1: {512: -20.0, 8192: -24.0, 16384: -24.0},     # 8 KB does it (16 KB adds nothing)
              2: {512: -20.0, 8192: -19.0, 16384: -18.0},     # longer is worse: stays short
              3: {512: -30.0}}
    usage = {0: 10.0, 1: 10.0, 2: 10.0, 3: 50.0}
    sizes, lines, _ = smp.plan_loops_valued(samples, usage, 239, 16384, lambda i, z: scores[i][z])
    assert sizes == {0: 16384, 1: 8192, 2: 512, 3: 512}
    assert any("organ" in l and "512 -> 16384" in l for l in lines)


def test_valued_loop_planner_spends_tight_room_on_the_best_value():
    organ, horn = _steady("organ"), _steady("horn")
    scores = {0: {512: -20.0, 8192: -22.0, 16384: -22.5}, 1: {512: -20.0, 8192: -26.0, 16384: -26.2}}
    # room for the attacks, the short loops and one 8 KB block: the horn's gain is bigger
    last = (2 * 2048 + 2 * 512 + 8192) // 256 - 1
    sizes, _, _ = smp.plan_loops_valued([organ, horn], {0: 10.0, 1: 10.0}, last, 16384, lambda i, z: scores[i][z])
    assert sizes == {0: 512, 1: 8192}


def test_a_loop_takes_back_drum_upgrades_worth_less_per_page():
    """With the value budget's drum upgrades on the same scale, a loop that doesn't fit takes
    back the cheapest ones (a drum's last step first) when each is worth less per page."""
    organ = _steady("organ")
    kick = smp.ModSample("Kick", np.zeros(8184), kind="drum")             # 8 KB block (upgraded 2 -> 4 -> 8 KB)
    snare = smp.ModSample("Snare", np.zeros(4088), kind="drum")           # 4 KB block (upgraded 2 -> 4 KB)
    scores = {0: {512: -20.0, 8192: -26.0, 16384: -26.5}}
    # room: attack, short loop, the two drums as upgraded, and 2 KB more: the 8 KB loop needs
    # 30 pages, so the 24 that Kick's two upgrades hold must come back too
    last = (2048 + 512 + 8192 + 4096 + 2048) // 256 - 1
    revert = [(0.010, 1, 4096, 8192, "Kick"), (0.030, 1, 2048, 4096, "Kick"), (0.500, 2, 2048, 4096, "Snare")]
    sizes, lines, over = smp.plan_loops_valued([organ, kick, snare], {0: 30.0}, last, 16384,
                                               lambda i, z: scores[i][z], total=30.0, revertible=revert)
    # the 8 KB loop (6 dB / 30 pages, 0.2/page) takes back both Kick steps, never the Snare's
    assert sizes[0] == 8192 and over == {1: 2048}
    assert sum(1 for l in lines if "takes back" in l) == 2
    # a loop worth less per page than every upgrade takes nothing back
    sizes, _, over = smp.plan_loops_valued([organ, kick, snare], {0: 0.01}, last, 16384,
                                           lambda i, z: scores[i][z], total=30.0, revertible=revert)
    assert sizes[0] == 512 and over == {}


def test_rate_summary_lists_every_sample_rate_but_the_rest():
    a = smp.ModSample("Organ 60", np.zeros(8), kind="melodic")
    a.rate = 12544.4
    k = smp.ModSample("Kick", np.zeros(8), kind="drum")
    k.rate = 24803.0
    r = smp.rest_sample()
    assert smp.rate_summary([a, k, r]) == "Organ 60:12544 Kick:24803"


def test_median_velocity_renders_each_sound_at_its_songs_median_and_keeps_levels_true():
    from migs.ntpsong import Note
    notes = [Note(0, 1, 60, v, 0, program=5) for v in (40, 50, 60, 90)] + [Note(0, 1, 36, 127, 9, program=0)]
    assert smp.median_velocities(notes, {}, 9) == {5: 55}
    seen = []

    class FakeMunt:
        def render(self, *, program, key, hold, velocity, volume):
            seen.append(velocity)
            return np.full(4410, velocity / 127.0)        # peak proportional to velocity

    try:
        smp.set_sample_velocities({5: 55, 7: 100})
        assert smp.sample_velocity(5) == 55 and smp.sample_velocity(7) == 100 and smp.sample_velocity(None) == 100
        fm = FakeMunt()
        smp.cached_render(fm, 5, 60, 0.5)
        smp.cached_render(fm, 5, 60, 0.5, velocity=100)
        assert seen == [55, 100]
        v, g = smp.velocity_response(lambda x: smp.cached_render(fm, 5, 60, 0.5, velocity=x), smp.sample_velocity(5))
        assert np.interp(55, v, g) == pytest.approx(1.0)              # gains are relative to the sampling velocity
        assert np.interp(100, v, g) == pytest.approx(100 / 55, rel=0.02)
    finally:
        smp.forget_renders()
    assert smp.sample_velocity(5) == 100                                # forget_renders resets it for the next song
