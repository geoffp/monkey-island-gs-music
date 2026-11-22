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
