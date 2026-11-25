"""msrompcm: an exact period from a k-period ROM loop, and how many periods it holds."""
import numpy as np

from migs import msrompcm


def wave_of(periods, n=2048, harmonics=((1, 1.0), (2, 0.6), (5, 0.2))):
    t = np.arange(n) / n * periods
    return sum(a * np.sin(2 * np.pi * h * t + h) for h, a in harmonics)


def test_exact_cycle_is_one_period_of_the_loop():
    w = wave_of(4)
    c = msrompcm.exact_cycle(w, 4, out=256)
    want = wave_of(1, n=256)
    assert np.max(np.abs(c - want)) < 1e-9


def test_exact_cycle_band_limits():
    c = msrompcm.exact_cycle(wave_of(4), 4, out=256, harmonics=2)
    assert np.max(np.abs(c - wave_of(1, n=256, harmonics=((1, 1.0), (2, 0.6))))) < 1e-9


def test_a_wave_an_octave_below_its_nominal_pitch_is_found():
    """Wave 50's case: nominally 8 periods, really 4 (odd harmonics of the lower octave)."""
    w = wave_of(4, harmonics=((1, 0.4), (2, 1.0), (4, 0.5), (3, 0.3)))
    assert msrompcm.self_match(w, 8) < 0.9
    k, corr = msrompcm.best_periods(w, 8)
    assert k == 4 and corr > 0.999


def test_a_wave_that_does_not_repeat_gets_no_rom_loop():
    rng = np.random.default_rng(1)
    k, corr = msrompcm.best_periods(rng.standard_normal(2048), 40)
    assert k == 0 and corr < msrompcm.EXACT


def test_flattening_undoes_the_envelope_within_its_caps():
    x = np.sin(np.arange(4000) * 0.3)
    e = np.linspace(0.05, 1.0, 4000)
    y, lost = msrompcm.flattened(x, e, limit=100.0)
    assert np.allclose(y[2000:] * e[2000:], x[2000:])                # no cap: x / e
    assert np.max(np.abs(y[:100])) <= msrompcm.MAX_BOOST + 1e-9       # the boost cap where e is small
    assert 0 < lost < 0.05
    y, lost2 = msrompcm.flattened(x, e, limit=1.5)
    assert np.max(np.abs(y)) <= 1.5 + 1e-9 and lost2 > lost          # the limiter holds the peak


def test_trim_ends_where_the_sound_stays_quiet():
    x = np.concatenate([np.ones(3200), 0.5 * np.ones(1600), 1e-3 * np.ones(3200)])
    assert msrompcm.trimmed_length(x, db=40) == 4800


def test_only_a_mixed_pcm_one_shot_and_synth_pair_gets_a_rom_attack():
    from types import SimpleNamespace as NS
    from migs import mt32rom
    table = [NS(loop=False), NS(loop=True)]
    p = lambda i, pcm, wave=0: NS(index=i, pcm=pcm, wave=wave)
    t = NS(partials=(p(0, True), p(1, False)), pairs=lambda: [(3, [p(0, True), p(1, False)])])
    assert msrompcm.attack_pair(t, 0b11, table)[0].index == 0
    looped = NS(partials=(p(0, True, 1), p(1, False)), pairs=lambda: [(3, [p(0, True, 1), p(1, False)])])
    assert msrompcm.attack_pair(looped, 0b11, table) is None
    ring = NS(partials=t.partials, pairs=lambda: [(4, list(t.partials))])
    assert mt32rom.PARTIAL_MIX[4 - 1] not in (0, 3) and msrompcm.attack_pair(ring, 0b11, table) is None


def test_only_a_pcm_one_shot_alone_in_its_generator_is_played_whole():
    from types import SimpleNamespace as NS
    table = [NS(loop=False), NS(loop=True)]
    p = lambda i, pcm, wave=0: NS(index=i, pcm=pcm, wave=wave)
    t = NS(partials=(p(0, True), p(1, False), p(2, True, 1)))
    assert msrompcm.lone_oneshot(t, 0b001, table).index == 0      # Trombone 2's PCM 23, split from its synth partial
    assert msrompcm.lone_oneshot(t, 0b011, table) is None           # with a synth partial: rom_attack's case
    assert msrompcm.lone_oneshot(t, 0b010, table) is None           # a synth partial
    assert msrompcm.lone_oneshot(t, 0b100, table) is None           # a looped PCM wave: rom_loop's case


def test_a_one_shot_wave_fits_8_kb_is_a_power_of_two_and_midi_synth_can_tune_it():
    from migs import midisynth_tuning as dt
    from migs.munt import SR
    x = np.sin(np.arange(int(0.9 * SR)) * 0.05)          # 0.9 s: too long for 8 KB at ATTACK_RATE
    a, rate, size, cut, lost = msrompcm.oneshot_wave(x, np.ones(len(x)), 10.0, 110.0, 45)
    assert size <= msrompcm.MAX_ATTACK_BYTES and size & (size - 1) == 0 and len(a) <= size
    assert not cut and abs(rate - msrompcm.MAX_ATTACK_BYTES / 0.9) < 2      # slowed to fit, whole
    dt.encode(dt.tuning_for(rate, 45, (size // 256).bit_length() - 1))     # in MIDI Synth's range
    short = x[:int(0.05 * SR)]
    a, rate, size, cut, lost = msrompcm.oneshot_wave(short, np.ones(len(short)), 10.0, 110.0, 96)
    assert rate >= dt.bytes_per_second(96, -4.0, (size // 256).bit_length() - 1)   # raised to octave 0 at key 96
    dt.encode(dt.tuning_for(rate, 96, (size // 256).bit_length() - 1))


def test_a_whole_loop_is_stored_big_enough_not_to_grit_at_the_lowest_key():
    from migs.docram import DOC_RATE
    assert msrompcm.whole_size(20.0, 100) == 2048                      # 2048 x 20 Hz: 1.6 bytes a sample
    n = msrompcm.whole_size(5.0, 100)                                  # 5 Hz: 4096 steps 0.78, 8192 1.56
    assert n == 8192 and n * 5.0 >= msrompcm.GRIT_STEP * DOC_RATE
    assert msrompcm.whole_size(0.5, 100) == msrompcm.WHOLE_MAX          # capped
    assert msrompcm.whole_size(20.0, 1500) == 4096                     # room for its harmonics


def test_a_whole_rom_loop_is_attack_and_loop_tuned_to_the_la32s_step():
    from types import SimpleNamespace
    from migs import midisynth_tuning as dt
    from migs.docram import Wave
    from migs.mt32bank import Melodic
    from migs.munt import SR
    wave = wave_of(76, harmonics=((1, 1.0), (3, 0.3)))                 # 76 periods in 2048 ROM samples
    s = Melodic({"name": "Marimba 2", "key": 60}, Wave("att", bytes([128]) * 2048),
                Wave("loop", bytes([100, 156]) * 128), 26000.0, 1.0, b"", 1.0, 100.0)
    m = {"key": 60, "low_key": 48}
    step = 180 / 256
    got = msrompcm._whole_loop(m, s, SimpleNamespace(wave=50, index=2), SimpleNamespace(length=2048), wave, step,
                               261.6, 64, 114, 0.97, log=lambda *a: None)
    assert got.attack is got.loop and got.loop.name == "loop"          # one wave: A once, then B, seamless
    assert got.rom_partials == (2, 2)                                  # both oscillators play partial 3 from the ROM
    n = len(got.loop.data)
    f_loop = step * SR / 2048
    assert n == msrompcm.whole_size(f_loop / 2, 1023) and min(got.loop.data) >= 1
    assert abs(got.rate - n * f_loop) < 1e-6                           # A plays the loop once per ROM loop
    size = (n // 256).bit_length() - 1
    a = dt.bytes_per_second(60, dt.tuning_for(got.rate, 60, size), size)
    b = dt.bytes_per_second(60, dt.tuning_for(440 * n / got.loop_cycles, 69, size), size)
    assert abs(a / b - 1) < 1e-9                                       # A and B in tune with each other
    y = np.frombuffer(got.loop.data, np.uint8).astype(float) - 128
    want = msrompcm.exact_cycle(wave, 1, out=n)
    assert np.corrcoef(y, want)[0, 1] > 0.999                          # the ROM's whole loop, resampled


def test_quiet_partials_are_measured_against_the_whole_sound_and_a_kept_one_shot_stays(monkeypatch):
    import numpy as np
    from migs import msrompcm
    monkeypatch.setattr(msrompcm.mt32rom, "with_partials", lambda tb, m: m)
    level = {1: 0.09, 2: 0.045, 4: 0.5, 8: 1.0, 15: 1.0}   # p1 a short one-shot, p2 a breath under it
    rms = lambda m: level.get(m, sum(v for k, v in level.items() if k in (1, 2, 4, 8) and m & k))
    rn = lambda program, key, hold, timbre: np.full(100, rms(timbre))
    # against the generator's loudest (p1), the breath is only -6 dB: kept
    assert msrompcm.loud_mask(b"", 0b0011, 60, 1.0, rn, log=lambda *_: None) == 0b0011
    # against the whole sound it is -26 dB: left out; so is p1 (-21 dB) unless it is kept
    assert msrompcm.loud_mask(b"", 0b0011, 60, 1.0, rn, log=lambda *_: None, against=15) == 0
    assert msrompcm.loud_mask(b"", 0b0011, 60, 1.0, rn, log=lambda *_: None, against=15, keep=0b0001) == 0b0001
