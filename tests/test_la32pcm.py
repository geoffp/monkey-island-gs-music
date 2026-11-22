# SPDX-License-Identifier: GPL-3.0-or-later
"""The LA32's PCM partials (migs.la32pcm, after Munt's LA32WaveGenerator.cpp and Partial.cpp),
the TVP (migs.mt32tvp, TVP.cpp) and dry renders (migs.munt): synthetic data, except the check
against Munt, which needs the user's ROMs."""

from pathlib import Path

import numpy as np
import pytest

from migs import la32pcm as lp
from migs import mt32rom as mr
from migs import mt32tva as tv
from migs import mt32tvp as tp
from migs import munt
from migs.ntpmod import doc_key

ROMS = Path(__file__).resolve().parent.parent / "original files" / "mt-32 roms"
SMF2WAV = Path(__file__).resolve().parent.parent / "vendor" / "munt" / "bin" / "mt32emu-smf2wav"


# --- the wave generator ---------------------------------------------------------------------

def test_step_keeps_8_fraction_bits():
    # pitch 20480 is one ROM sample a sample; Trombone 2's attack at key 46 asks 29.43/256, gets 29
    assert int(lp.step(20480)) == 256
    assert int(lp.step(20480 + 4096)) == 512
    assert int(lp.step(7698)) == 29
    assert lp.exact_step(7698) == pytest.approx(29.43, abs=0.01)
    assert lp.step_cents(7698) == pytest.approx(-25.7, abs=0.1)
    assert lp.step_cents(20480) == 0.0


def test_log_samples_unlog_to_their_magnitude_and_attenuate_by_octaves():
    # ROM word: sign + 15 bits; (32787 - |s|) << 1 is the attenuation in 1/4096 octave
    loud = lp.unlog(lp.log_sample(np.array([32767]), np.array([0]))[0])
    half = lp.unlog(lp.log_sample(np.array([32767]), np.array([4096]))[0])
    assert int(loud[0]) == 8135                # (32787 - 32767) * 2 = 40/4096 octave below 8191
    assert int(half[0]) == int(loud[0]) >> 1
    _, neg = lp.log_sample(np.array([-32768 + 5, 5]), np.array([0, 0]))
    assert list(neg) == [True, False]
    assert int(lp.unlog(lp.log_sample(np.array([0]), np.array([70000]))[0])[0]) == 0    # clipped: silent


def test_a_loop_wraps_its_whole_length_and_a_one_shot_stops():
    steps = np.full(10, 256)
    pos, stop = lp.positions(steps, 4, loop=True)
    assert list(pos >> 8) == [0, 1, 2, 3, 0, 1, 2, 3, 0, 1] and stop == 10
    pos, stop = lp.positions(steps, 4, loop=False)
    assert stop == 3                            # sample 3's advance passes the end: already silent
    assert list(pos[:3] >> 8) == [0, 1, 2]


def test_interpolation_has_a_7_bit_factor_and_a_one_shot_ends_silent():
    rom = np.array([20000, 20000, 0, 0], dtype=np.int64)       # two equal loud samples, then silence
    w = mr.PcmWave(addr=0, length=4, loop=False, pitch=20480)
    pitch = np.full(8, 20480 - 4096)                           # half a sample a sample
    out = lp.wave_samples(rom, w, pitch, np.zeros(8, np.int64))
    assert out[0] == out[1] == out[2] > 0                      # 0, 0.5, 1.0: between equal samples
    assert 0 < out[3] < out[2]                                 # 1.5: halfway to a quiet one
    assert list(out[6:]) == [0, 0]                             # the one-shot has ended
    flat = lp.wave_samples(rom, w, pitch, np.zeros(8, np.int64), interpolate=False)
    assert flat[3] == flat[2]                                  # a ring slave: first sample only


def test_old_mt32_pan_has_8_positions():
    assert lp.midi_pan(64) == 7 and lp.midi_pan(127) == 14 and lp.midi_pan(0) == 0
    left, right = lp.pan_values(7)                             # & 0x0E: 6
    assert (left, right) == (3511, 4681)
    assert lp.pan_values(14) == (8192, 0) and lp.pan_values(0) == (0, 8192)


# --- TVA details la32pcm turns on -------------------------------------------------------------

def tva(levels, time=(0, 30, 30, 30, 30)):
    return tv.Tva(level=100, velo_sens=0, bias_point1=0, bias_level1=12, bias_point2=0, bias_level2=12,
                  time_keyfollow=0, time_velo_sens=0, time=time, env_level=levels, resonance=0)


def test_old_mt32_zero_levels_quirk_silences_only_at_a_zero_sustain():
    # L100/0/0/0 (Violin 2 p1): without the quirk, phase 2 already ramps to silence; the old
    # MT-32 ramps phases 2 and 3 to the base amp, and only phase 4 (sustain 0) to 0
    t = tva((100, 0, 0, 0))
    plain = tv.amp_curve(tv.tva_points(t, 60, 100, 1.0), 64000)
    quirk = tv.amp_curve(tv.tva_points(t, 60, 100, 1.0, zero_levels_quirk=True), 64000)
    assert plain[4000] == 0 and quirk[4000] > 40
    assert quirk[60000] == 0


def test_recalc_sustain_brings_a_level_held_sustain_back_up_a_unit():
    # phase 4 at the sustain's level ramps to one unit below it (for an interrupt); the TVP's
    # pitch updates call recalcSustain, which ramps back up to the true target
    t = tva((100, 100, 100, 100), time=(0, 0, 0, 1, 25))
    held = tv.amp_curve(tv.tva_points(t, 60, 100, 1.5, seconds=2.0), 64000)
    up = tv.amp_curve(tv.tva_points(t, 60, 100, 1.5, seconds=2.0, recalc_ticks=list(range(0, 64000, 8))), 64000)
    assert held[40000] == 175.0 and up[40000] == 176.0


# --- the TVP ----------------------------------------------------------------------------------

def test_glibc_rand_from_seed_1():
    r = tp.GlibcRand()
    assert [r(), r(), r()] == [1804289383, 846930886, 1681692777]


def params(depth=0, levels=(50, 50, 50, 50, 50), time=(0, 0, 0, 0), lfo=(0, 0, 0), keyfollow=11):
    return tp.TvpParams(coarse=36, fine=50, keyfollow=keyfollow, bender=0, waveform=0, depth=depth, velo_sens=0,
                        time_keyfollow=0, time=time, level=levels, lfo_rate=lfo[0], lfo_depth=lfo[1],
                        lfo_mod_sens=lfo[2])


def test_base_pitch_of_a_pcm_wave_at_middle_c_is_its_own_pitch():
    # keyfollow 11 is 1:1; the old MT-32's key shift quirk adds coarse (24 + 12 - 36) = 0
    assert tp.base_pitch(params(), 60, 20480) == 20480
    assert tp.base_pitch(params(), 72, 20480) == 20480 + 4096


def test_a_flat_pitch_envelope_holds_the_base_pitch():
    pitch, ticks = tp.pitch_curve(params(), 60, 100, 20480, 3200)
    assert set(pitch) == {20480}
    assert ticks and all(b - a in (8, 9, 10, 11) for a, b in zip(ticks, ticks[1:]))    # 8 + rand & 3


def test_a_pitch_envelope_starts_off_its_level_and_ends_at_the_base():
    # level 0 at depth 10 starts well below; levels 50 then: back to the base pitch
    pitch, _ = tp.pitch_curve(params(depth=10, levels=(0, 50, 50, 50, 50), time=(20, 20, 20, 20)), 60, 100,
                              20480, 32000)
    assert pitch[0] < 20480 - 1000
    assert pitch[-1] == 20480


# --- dry renders ------------------------------------------------------------------------------

def test_dry_streams_double_each_la32_stream_and_sum_them_clipped():
    raw = np.array([[100, -200, 10, 20], [20000, 0, 20000, 0]], dtype=">i2").tobytes()
    out = munt.dry_streams(raw, length=4)
    assert out.shape == (4, 2) and out.dtype == np.int16
    assert list(out[0]) == [220, -360]                     # 2*100 + 2*10, 2*-200 + 2*20
    assert list(out[1]) == [32767, 0]                      # 32767 + 32767, clipped
    assert list(out[3]) == [0, 0]                          # padded to the normal render's length


def test_dry_is_part_of_every_cache_key():
    m = munt.Munt(Path("s"), Path("r"), Path("c"))
    d = m._replace(dry=True)
    assert m.sound_tag(13) == "p013" and d.sound_tag(13) == "p013-dry"
    assert doc_key(m, 13) == 13 and doc_key(d, 13) == "p013-dry"


# --- the check against Munt (the user's ROMs) -------------------------------------------------

@pytest.mark.skipif(not ((ROMS / "MT32_Control.ROM").exists() and (ROMS / "mt32_pcm.rom").exists()
                         and SMF2WAV.exists()), reason="needs the MT-32 ROMs and `just fetch-munt`")
def test_pcm_partials_match_munt(tmp_path):
    ctrl = mr.read_control(ROMS / "MT32_Control.ROM")
    rom = mr.read_pcm_log(ROMS / "mt32_pcm.rom")
    assert len(rom) == mr.PCM_ROM_SAMPLES
    tb = ctrl.timbre_bytes(13)                     # Pipe Org 2: partial 2's pitch envelope
    cases = [lp.Case("Pipe Org 2 p2", tb, 1, 73), lp.Case("Pipe Org 2 p1", tb, 0, 60)]
    rows = lp.check(cases, ctrl, rom, SMF2WAV, ROMS, tmp_path, log=lambda *_: None)
    assert all(r[1] >= 35 for r in rows), [(r[0].name, r[1]) for r in rows]
