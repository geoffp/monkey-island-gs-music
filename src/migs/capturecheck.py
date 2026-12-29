# SPDX-License-Identifier: GPL-3.0-or-later
"""Find dropouts in a song recorded from the emulator, against the DOC render of its MOD
(docrender, linear volume as emulators play it). Two kinds, two tests:

- **silence put in**: a run of exact zeros while the render is sounding (GSSquared pads with 50 ms
  when its queue runs dry, SDL with the rest of a block);
- **sound lost or added**: the recording's delay behind the render, tracked over 3 s windows of
  note onsets, shifts and stays shifted. A slow drift isn't a fault: SenseiPlay's tempo is up to 0.5% off the render's.

The levels and exact waveforms aren't compared: notes start at slightly different phases.
"""
from __future__ import annotations

import numpy as np

RATE = 44100
HOP = 88                         # 2 ms
WIN_S, STEP_S = 3.0, 0.5         # a delay is measured over this, this often
LEAD_REACH_S, REACH_S = 0.4, 0.1 # search around the expected delay: first window, later ones
GAP_S = 0.005                    # least run of zeros that counts
JUMP_S = 0.010                   # least lasting shift of the delay (GSSquared skips whole 17 ms frames)
SIDE = 7                         # delays (3.5 s) whose median is taken on each side of a shift
QUIET = 20                       # a render peak (of 32767) below this is silence


def _onsets(x: np.ndarray) -> np.ndarray:
    """(bands, frames): rises of the log spectrum over 8 ms, in 29 bands, every HOP."""
    from scipy.signal import stft
    _, _, z = stft(x, RATE, nperseg=1024, noverlap=1024 - HOP, padded=False)
    level = np.log1p(np.abs(z) / 3)
    edges = np.unique(np.geomspace(2, level.shape[0] - 1, 30).astype(int))
    bands = np.stack([level[a:b].mean(0) for a, b in zip(edges[:-1], edges[1:])])
    return np.maximum(bands[:, 4:] - bands[:, :-4], 0)


def delays(x: np.ndarray, ref: np.ndarray, lead: float) -> np.ndarray:
    """Rows of (s in ref, delay of x behind ref in s), from mono sound; `lead`: the delay expected at first."""
    a, b = _onsets(ref), _onsets(x)
    n, out = int(WIN_S * RATE / HOP), []
    lag, reach = int(lead * RATE / HOP), int(LEAD_REACH_S * RATE / HOP)
    for s in range(0, a.shape[1] - n, int(STEP_S * RATE / HOP)):
        w = a[:, s:s + n]
        w = w - w.mean(1, keepdims=True)
        if not w.any():
            continue
        best, at = -1.0, None
        for k in range(lag - reach, lag + reach + 1):
            if s + k < 0 or s + k + n > b.shape[1]:
                continue
            v = b[:, s + k:s + k + n]
            v = v - v.mean(1, keepdims=True)
            r = float((w * v).sum() / np.sqrt((w * w).sum() * (v * v).sum() + 1e-9))
            if r > best:
                best, at = r, k
        if at is None:
            break
        lag, reach = at, int(REACH_S * RATE / HOP)
        out.append((s * HOP / RATE, at * HOP / RATE))
    return np.array(out).reshape(-1, 2)


def shifts(d: np.ndarray) -> list[tuple[float, float]]:
    """(s in ref, shift in s) where the delay moves for good: medians before and after, with the
    steady tempo difference taken out. One window alone may be off by 30 ms in sparse music."""
    if len(d) < 4:
        return []
    # the drift: the median slope between delays a third of the song apart (single shifts don't sway it)
    n = max(1, len(d) // 3)
    drift = np.median((d[n:, 1] - d[:-n, 1]) / (d[n:, 0] - d[:-n, 0]))
    r = d[:, 1] - drift * d[:, 0]
    step = np.array([np.median(r[k:k + SIDE]) - np.median(r[max(0, k - SIDE):k]) if 2 <= k <= len(r) - 2 else 0.0
                     for k in range(len(r))])
    out = []
    while np.abs(step).max() > JUMP_S:
        k = int(np.argmax(np.abs(step)))
        out.append((float(d[k, 0]), float(step[k])))
        step[max(0, k - SIDE):k + SIDE + 1] = 0         # the same shift, seen from beside it
    return sorted(out)


def zero_runs(x: np.ndarray) -> list[tuple[int, int]]:
    """(start, end) of each run of at least GAP_S where every channel is exactly 0, inside the sound."""
    z = np.concatenate([[0], (np.abs(x).max(1) == 0).astype(np.int8), [0]])
    e = np.flatnonzero(np.diff(z))
    return [(int(a), int(b)) for a, b in zip(e[::2], e[1::2])
            if b - a >= GAP_S * RATE and a > 0 and b < len(x)]


def dropouts(x: np.ndarray, ref: np.ndarray, lead: float = 0.65) -> list[str]:
    """What is wrong with recording `x` of `ref` (both frames x 2 at RATE), in words; [] if nothing."""
    x, ref = np.asarray(x, dtype=float), np.asarray(ref, dtype=float)
    if not x.any():
        return ["no sound at all"]
    d = delays(x.sum(1), ref.sum(1), lead)
    if not len(d):
        return ["too short to compare with the render"]
    bad = []
    for a, b in zero_runs(x):
        lag = float(np.interp(a / RATE - d[0, 1], d[:, 0], d[:, 1]))
        i, j = int(a - lag * RATE), int(b - lag * RATE)
        # silent in the render too (allowing 10 ms of timing): a rest. Past its end (a loop's
        # next pass) there's nothing to compare with, so any gap counts.
        m = min(int(0.01 * RATE), (j - i) // 3)
        want = ref[max(0, i + m):max(0, j - m)]
        if len(want) and np.abs(want).max() < QUIET:
            continue
        bad.append(f"{1000 * (b - a) / RATE:.0f} ms of silence at {a / RATE:.2f} s")
    for at, by in shifts(d):
        where = at + float(np.interp(at, d[:, 0], d[:, 1])) + WIN_S / 2
        bad.append(f"timing shifts by {1000 * by:+.0f} ms near {where:.0f} s")
    return bad
