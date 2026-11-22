"""ntplayers.row_plan: a layer's rows take turns at a volume and a slide toward its pitch curve."""
import numpy as np

from migs import ntplayers
from migs.ntpsamples import PAL

PERIODS = [int(round(1712 / 2 ** (i / 12))) for i in range(72)]      # ProTracker-like table


def plan(rate, env, delay=0, speed=3, row_s=0.08):
    nl = ntplayers.NoteLayer(np.asarray(env, float), np.asarray(rate, float))
    return ntplayers.row_plan(nl, data_rms=0.5, gain=1.0, ref=1.0, row_s=row_s, speed=speed,
                              delay_ticks=delay, periods=PERIODS)


def test_rows_alternate_volume_and_slide_and_follow_a_falling_pitch():
    t = np.arange(300) * ntplayers.FRAME_S                         # 3 s
    rate = 18000 * 2 ** (-t / 2)                                     # an octave down in 2 s
    note, cells = plan(rate, np.full(300, 0.25))
    assert abs(np.log2(PERIODS[note] / (PAL / 18000))) < 1 / 24      # nearest note to the start
    assert cells[0] == (0xC, 32)                                     # 64 x 0.25 / 0.5
    p = PERIODS[note]
    for k, (eff, par) in enumerate(cells[1:-1], 1):
        if k % 2 == 0:
            assert eff in (-1, 0xC)                                  # volume rows (unchanged: empty)
        else:
            assert eff in (-1, ntplayers.FX_PORTA_DOWN)              # falling pitch: period up
            p += 2 * par if eff == ntplayers.FX_PORTA_DOWN else 0
    want = PAL / rate[int((len(cells) - 2) * 0.08 / ntplayers.FRAME_S) - 1]
    assert abs(np.log2(p / want)) < 0.05                             # where the curve went
    assert cells[-1] == (0xC, 0)                                     # ends silent


def test_a_delayed_note_puts_its_first_volume_on_the_next_row():
    note, cells = plan(np.full(100, 18000.0), np.full(100, 0.25), delay=1)
    assert cells[0] == (-1, 0) and cells[1] == (0xC, 32)
    # the first slide row takes the table note's period to the one wanted (197 -> 197.06: 1 ... ),
    # then a steady layer needs nothing more
    assert cells[2][0] in (-1, ntplayers.FX_PORTA_UP, ntplayers.FX_PORTA_DOWN)
    assert all(e == -1 for e, _ in cells[3:-1])
