# SPDX-License-Identifier: GPL-3.0-or-later
"""The steal check's analysis (midisynth_stealcheck), on synthetic DOC logs: voices cut into
notes, notes matched by time and frequency, steals and release tails found."""

from migs.midisynth import Bank, Instrument, SeqItem, Sequence, envelope, wavelist
from migs.midisynth_stealcheck import (A4_FREQ, analyse_rows, episodes, frame_times, note_freqs, played_keys, tails,
                                       zone_index)

DT = 0.02
WL = [wavelist(127, 0, (0, 0, 255, 4, 0, 0))]       # octave 4: A4 = 2197 on both oscillators
QUICK = Instrument.build("Q", (envelope(release1=(0, 31)), WL))
BANK = Bank("W", 16, [QUICK] * 16)
HALTED = [0, 1, 0, 0, 0, 0]


def freq(key):
    return round(A4_FREQ * 2 ** ((key - 69) / 12))


def log(seconds, voices):
    """Rows sampled every DT; `voices` maps voice -> [(t0, t1, key, restart_attack)]: the voice
    runs that key from t0 to t1 (generator 1 A and B), oscillator A starting again at t0 when
    restart_attack."""
    rows = []
    for i in range(round(seconds / DT)):
        t = i * DT
        o = [list(HALTED) for _ in range(32)]
        for v, spans in voices.items():
            for t0, t1, key, *_ in spans:
                if t0 <= t < t1:
                    for k in range(4):
                        o[4 * v + k] = [freq(key), 0, 100, 0, 0, 0]
        rows.append({"t": round(t, 4), "tick": round(t * 60) & 0xFFFF, "o": o})
    return rows


def seq(notes):
    """notes: (slot, key, on s, off s); tempo 60 = 192 ticks a second."""
    items = []
    for slot, key, on, off in notes:
        items.append(SeqItem(0, round(on * 192), 0x90 | slot, bytes([key, 100])))
        items.append(SeqItem(0, round(off * 192), 0x80 | slot, bytes([key, 64])))
    items.sort(key=lambda i: (i.time, i.status & 0xF0 == 0x90))
    return Sequence("B", items, tempo=60)


def test_frame_times_unwrap_the_tick_counter():
    rows = [{"t": i * 0.5, "tick": (0xFFF0 + 30 * i) & 0xFFFF} for i in range(6)]
    ts = frame_times(rows)
    assert all(abs((b - a) - 0.5) < 1e-6 for a, b in zip(ts, ts[1:]))


def test_note_freqs_follow_the_tuning():
    assert [round(f) for f in note_freqs(BANK, 0, 69)[0]] == [A4_FREQ, A4_FREQ]
    assert round(note_freqs(BANK, 0, 81)[0][0]) == 2 * A4_FREQ


def test_low_keys_fold_up_by_octaves_and_zones_take_keys_below_their_top_key():
    assert played_keys(7) == [43] and played_keys(24) == [36] and played_keys(31) == [43] and played_keys(40) == [40]
    kit = Instrument.build("K", (envelope(), [wavelist(8, 2, (1, 0, 255, 4, 0, 0)), wavelist(127, 2, (2, 0, 255, 4, 0, 0))]))
    assert zone_index(kit, 7) == 0 and zone_index(kit, 8) == 1 and zone_index(kit, 127) is None


def test_episodes_split_on_a_new_frequency_and_end_on_halt():
    rows = log(2, {0: [(0.1, 0.5, 60), (0.5, 0.9, 64)], 1: [(0.2, 0.4, 67)]})
    eps = episodes(rows, frame_times(rows))
    assert [(e.voice, e.freq_a, e.ended_by) for e in eps] == [(0, freq(60), "restart"), (1, freq(67), "halt"),
                                                            (0, freq(64), "halt")]


def test_a_clean_song_has_no_steals_and_its_tails_are_measured():
    s = seq([(0, 60, 0.5, 1.0), (0, 64, 1.0, 1.5), (0, 67, 1.2, 1.6)])
    # each voice rings 0.1 s past its note-off (the sequence runs 0.25 s behind the DOC)
    rows = log(3, {0: [(0.75, 1.35, 60)], 1: [(1.25, 1.85, 64)], 2: [(1.45, 1.95, 67)]})
    res = analyse_rows(rows, s, BANK)
    assert all(n.ep is not None for n in res.notes)
    assert res.steals == [] and res.max_voices == 2
    assert abs(res.clock.offset(1.0) - 0.25) < 0.04       # one sample
    ts = [t for v in tails(res).values() for t in v]
    assert len(ts) == 3 and all(0.05 < t.busy_s < 0.15 for t in ts)


def test_a_held_note_taken_by_another_is_a_steal_and_a_missing_one_is_dropped():
    s = seq([(0, 60, 0.5, 2.0), (0, 64, 0.6, 1.0), (0, 67, 1.0, 2.0), (0, 72, 1.5, 2.0), (0, 74, 1.7, 2.0)])
    # 67 takes 60's voice at 1.0 although 60 is held to 2.0; 74 never sounds
    rows = log(3, {0: [(0.5, 1.0, 60), (1.0, 2.0, 67)], 1: [(0.6, 1.0, 64)], 2: [(1.5, 2.0, 72)]})
    res = analyse_rows(rows, s, BANK)
    kinds = sorted((st.kind, st.note.key) for st in res.steals)
    assert kinds == [("dropped", 74), ("held", 60)]


def test_a_restrike_played_on_its_own_voice_is_not_dropped():
    s = seq([(0, 60, 0.5, 1.0), (0, 60, 1.0, 1.5), (0, 64, 0.6, 0.9)])
    # key 60 struck again at 1.0: MIDI Synth restarts it on the same voice (same frequency),
    # seen only as its volume jumping back up
    rows = log(2, {0: [(0.5, 1.5, 60)], 1: [(0.6, 0.9, 64)]})
    for r in rows:
        if 0.5 <= r["t"] < 1.5:
            r["o"][0][2] = r["o"][1][2] = round(100 - 80 * ((r["t"] - 0.5) % 0.5) / 0.5)
    res = analyse_rows(rows, s, BANK)
    assert [(st.kind, st.note.key) for st in res.steals] == [("restruck", 60)]
    assert not any(t.busy_s > 0.3 for v in tails(res).values() for t in v)   # the voice's restrike isn't a tail


def test_frame_gaps_are_where_the_sampler_stalled():
    from migs.midisynth_stealcheck import frame_gaps
    times = [0.0, 0.017, 0.034, 1.4, 1.417, 1.5]
    assert frame_gaps(times, 0.017) == [(0.034, 1.4)]          # 83 ms (under 5 frames) is no gap
    assert frame_gaps([0.0, 0.017, 0.034], 0.017) == []
