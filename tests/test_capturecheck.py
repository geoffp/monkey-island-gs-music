"""migs.capturecheck: dropouts found in a recording, and only dropouts."""
import numpy as np
import pytest

from migs import capturecheck as c

R = c.RATE


def song(seconds: float = 12.0, tempo: float = 1.0, rest: bool = True) -> np.ndarray:
    """Decaying notes at uneven times, with one rest of exact silence (5.0-5.2 s)."""
    rng = np.random.default_rng(1)
    y = np.zeros((int(seconds * R / tempo), 2))
    t = 0.0
    while t < seconds - 0.5:
        i, n = int(t * R / tempo), int(0.6 * R)
        k = np.arange(n) / R
        note = 6000 * np.exp(-4 * k) * np.sign(np.sin(2 * np.pi * rng.uniform(100, 900) * k))
        y[i:i + n] += note[:len(y) - i, None]
        t += rng.uniform(0.08, 0.35)
    if rest:
        y[int(5.0 * R / tempo):int(5.2 * R / tempo)] = 0
    return np.round(y)


def recorded(y: np.ndarray, lead: float = 0.65) -> np.ndarray:
    return np.concatenate([np.zeros((int(lead * R), 2)), y, np.zeros((R // 2, 2))])


@pytest.mark.parametrize("tempo", [1.0, 0.995, 1.005])
def test_a_clean_recording_passes_with_its_rest_and_a_small_tempo_difference(tempo):
    assert c.dropouts(recorded(song(tempo=tempo)), song()) == []


def test_silence_put_in_is_found():
    y = song()
    x = np.concatenate([y[:8 * R], np.zeros((2205, 2)), y[8 * R:]])
    bad = c.dropouts(recorded(x), y)
    assert any("50 ms of silence at 8.65 s" in b for b in bad)
    assert any("timing shifts by +5" in b or "timing shifts by +4" in b for b in bad)


def test_sound_overwritten_with_silence_is_found():
    x = song()
    x[8 * R:8 * R + 441] = 0
    assert c.dropouts(recorded(x), song()) == ["10 ms of silence at 8.65 s"]


def test_a_skipped_video_frame_of_sound_is_found():
    y = song()
    x = np.delete(y, np.s_[7 * R:7 * R + R // 60], axis=0)
    bad = c.dropouts(recorded(x), y)
    assert bad and all("timing shifts by -" in b for b in bad)


def test_no_sound_is_a_fault():
    assert c.dropouts(np.zeros((5 * R, 2)), song()) == ["no sound at all"]
