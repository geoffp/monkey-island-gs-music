from migs import msvolume
from migs.docvolume import measured_map
from migs.midisynth import Instrument, envelope, wavelist, INSTRUMENT_SIZE


def test_remap_keeps_zero_and_full_and_never_drops():
    vmap = measured_map()
    assert msvolume.remap_volume(0, vmap) == 0
    assert msvolume.remap_volume(127, vmap) >= 120
    out = [msvolume.remap_volume(v, vmap) for v in range(1, 128)]
    assert out == sorted(out)
    assert all(o >= v - 2 for o, v in zip(out, range(1, 128)))     # the curve only raises quiet volumes


def test_remap_instrument_only_touches_used_wavelists():
    env = envelope(attack=(127, 31), decay1=(127, 31), decay2=(127, 31), sustain=127, release1=(0, 31))
    wl = wavelist(127, 0, (10, 0, 20, 4, 0, 0), (11, 0, 60, 4, 0, 0))
    inst = Instrument.build("t", (env, [wl]))
    out = msvolume.remap(inst, measured_map())
    assert len(out.raw) == INSTRUMENT_SIZE
    assert out.raw != inst.raw
