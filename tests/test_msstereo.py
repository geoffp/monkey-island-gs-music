# SPDX-License-Identifier: GPL-3.0-or-later
"""MT-32 panning for MIDI Synth instruments (msstereo): Stereo fields and volume splits."""

from migs.midisynth import Instrument, envelope, wavelist
from migs.msstereo import LEFT, RIGHT, cc10_left, gen2_silent, left_share, place

ENV = envelope(release1=(0, 20))
OFF = envelope(attack=(0, 31), decay1=(0, 31), decay2=(0, 31), sustain=0, release1=(0, 31), velocity_gain=0)
SILENCE = (0, 0, 0, 4, 0, 0)


def single(vol=100, zones=1):
    wls = [wavelist(60 + 10 * i if i < zones - 1 else 127, 3, (2 + i, 3, vol, 4, 0, 0), (10 + i, 0, vol, 4, 0, 0))
           for i in range(zones)]
    return Instrument.build("S", (ENV, wls), (OFF, [wavelist(127, 0, SILENCE, SILENCE)] * zones))


def wl(raw, gen, i=0):
    at = gen * 144 + 16 + i * 16
    return raw[at:at + 16]


def test_mt32_pan_law():
    assert left_share(14) == 1 and left_share(0) == 0 and left_share(7) == 6 / 14     # even steps
    assert cc10_left(127) == 1 and cc10_left(64) == 6 / 14 and cc10_left(0) == 0       # MT-32 sense: 127 is left


def test_a_centred_single_sound_plays_on_both_sides_with_its_volume_split():
    inst = single(100)
    assert gen2_silent(inst.raw)
    out = place(inst, 0.5).raw
    a, b = wl(out, 0), wl(out, 1)
    assert a[2] == LEFT and b[2] == RIGHT
    assert (a[6], a[12], b[6], b[12]) == (50, 50, 50, 50)          # A and B volumes, each side
    assert out[144:160] == inst.raw[:16]                            # generator 2 takes generator 1's envelope
    assert a[4] == b[4] and a[10] == b[10]                          # the same waves


def test_a_part_panned_all_the_way_stays_on_one_side():
    out = place(single(100), 0.0).raw
    assert wl(out, 0)[2] == RIGHT and wl(out, 1)[2] == RIGHT
    assert wl(out, 0)[6] == 0 and wl(out, 1)[6] == 100


def test_a_pairs_instrument_keeps_its_generators_and_goes_to_the_nearest_side():
    g1 = (ENV, [wavelist(127, 3, (2, 3, 90, 4, 0, 0), (10, 0, 90, 4, 0, 0))])
    g2 = (ENV, [wavelist(127, 3, (20, 3, 70, 4, 0, 0), (30, 0, 70, 4, 0, 0))])
    inst = Instrument.build("P", g1, g2)
    assert not gen2_silent(inst.raw)
    for l, sides in ((0.9, (LEFT, LEFT)), (0.1, (RIGHT, RIGHT)), (0.5, (LEFT, RIGHT))):
        out = place(inst, l).raw
        assert (wl(out, 0)[2], wl(out, 1)[2]) == sides
        assert wl(out, 0)[6] == 90 and wl(out, 1)[6] == 70          # volumes unchanged


def test_a_beating_pairs_instrument_stays_on_one_side():
    g1 = (ENV, [wavelist(127, 3, (2, 3, 90, 4, 0, 0), (10, 0, 90, 4, 0, 0))])
    g2 = (ENV, [wavelist(127, 3, (20, 3, 70, 4, 0, 0), (30, 0, 70, 4, 0, 0))])
    inst = Instrument.build("P", g1, g2)
    for l, sides in ((0.9, (LEFT, LEFT)), (0.57, (LEFT, LEFT)), (0.43, (RIGHT, RIGHT))):
        out = place(inst, l, together=True).raw
        assert (wl(out, 0)[2], wl(out, 1)[2]) == sides


def test_a_centred_pairs_instrument_kept_together_takes_the_given_side():
    g1 = (ENV, [wavelist(127, 3, (2, 3, 90, 4, 0, 0), (10, 0, 90, 4, 0, 0))])
    g2 = (ENV, [wavelist(127, 3, (20, 3, 70, 4, 0, 0), (30, 0, 70, 4, 0, 0))])
    inst = Instrument.build("P", g1, g2)
    for side in (LEFT, RIGHT):
        out = place(inst, 0.5, together=True, centre_side=side).raw
        assert (wl(out, 0)[2], wl(out, 1)[2]) == (side, side)
    out = place(inst, 0.9, together=True, centre_side=RIGHT).raw   # off centre: the nearer side
    assert (wl(out, 0)[2], wl(out, 1)[2]) == (LEFT, LEFT)


def test_kit_zones_each_take_their_own_pan():
    out = place(single(100, zones=3), [1.0, 0.5, 0.0]).raw
    assert [wl(out, 0, i)[2] for i in range(3)] == [LEFT, LEFT, RIGHT]
    assert [wl(out, 1, i)[6] for i in range(3)] == [0, 50, 100]
    assert [wl(out, 0, i)[0] for i in range(3)] == [wl(out, 1, i)[0] for i in range(3)]   # zones line up
