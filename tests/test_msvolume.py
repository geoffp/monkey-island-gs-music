import math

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


def test_register_follows_midi_synths_measured_registers():
    # docs/iigs-midisynth.md "Measured: the DOC volume MIDI Synth writes" (GSSquared, 2026-11-21/23)
    assert abs(msvolume.register(127, 127, 127) - 125) < 1
    assert abs(msvolume.register(64, 100, 127) - 56) < 2            # gain 4
    assert abs(msvolume.register(127, 1, 127) - 48) < 1
    assert abs(msvolume.register(64, 32, 127, gain0=True) - 22) < 1  # gain 0: x volume
    assert msvolume.register(8, 127, 127) == 16                     # the floor
    assert abs(msvolume.register(127, 127, 64) - 62) < 1


def _bank_and_seq(vels, cc7=100, vol=64, sustain=64):
    from migs.midisynth import Bank, SeqItem, Sequence
    env = envelope(attack=(127, 31), decay1=(127, 31), decay2=(127, 31), sustain=sustain, decay3_rate=20,
                   release1=(0, 20))
    inst = Instrument.build("t", (env, [wavelist(127, 0, (10, 0, vol, 4, 0, 0), (11, 0, vol // 2, 4, 0, 0))]))
    empty = Instrument("", bytes(INSTRUMENT_SIZE))
    bank = Bank("W", 1, [inst] + [empty] * 15)
    items = [SeqItem(0, 0, 0xB0, bytes([7, cc7]))]
    items += [SeqItem(0, 96 * (i + 1), 0x90, bytes([60, v])) for i, v in enumerate(vels)]
    seq = Sequence("B", items=items)
    seq.channel_volume[0] = cc7
    return bank, seq


def test_real_levels_puts_each_notes_level_in_its_velocity_through_the_curve():
    curve = msvolume.Curve()
    bank, seq = _bank_and_seq([127, 40])
    lin = [msvolume.register(64, v, 100) for v in (127, 40)]
    out, bank2, rep = msvolume.real_levels(seq, bank, curve)
    raw = bank2.instruments[0].raw
    assert out.channel_volume[0] == 127 and out.items[0].data == bytes([7, 127])
    assert raw[14] == 0                                             # velocity gain 0
    assert raw[0] == 127                                            # envelope peak
    v_loud, v_quiet = out.items[1].data[1], out.items[2].data[1]
    assert v_loud == 127                                            # the loudest note at register 125
    real = [curve.level(msvolume.register(127, v, 127, gain0=True)) for v in (v_loud, v_quiet)]
    want = 20 * math.log10(lin[1] / lin[0])
    assert abs((real[1] - real[0]) - want) < 1.0                    # the linear difference, on the real DOC
    assert rep.gain_db > 0
    at = 16                                                         # gen 1, wavelist 0
    assert raw[at + 6] == 127 and 0 < raw[at + 12] < 127            # loudest oscillator full, the other below


def test_real_levels_maps_envelope_levels_through_the_curve_and_keeps_segment_times():
    curve = msvolume.Curve()
    bank, seq = _bank_and_seq([90, 90, 90])
    out, bank2, _ = msvolume.real_levels(seq, bank, curve)
    raw = bank2.instruments[0].raw
    reg = msvolume.register(127, out.items[1].data[1], 127, gain0=True)
    got = curve.level(reg * raw[6] / 127) - curve.level(reg)
    assert abs(got - 20 * math.log10(64 / 127)) < 1.5               # sustain still about -6 dB below the peak
    assert raw[6] > 64                                              # higher in register terms
    assert raw[7] < 20                                              # decay 3 slower: the fade falls into the foot otherwise
