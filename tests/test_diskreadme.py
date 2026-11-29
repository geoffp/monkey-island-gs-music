# SPDX-License-Identifier: GPL-3.0-or-later
"""The NTP disk's README is a template filled in from the build (migs.diskreadme): the song
count, file names and SenseiPlay placeholders aren't written into config."""

import subprocess
from pathlib import Path

import pytest

from migs import diskreadme as dr

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "config/games/monkey/disk/README.TXT"


def stage(tmp_path, variants=("INST.PER.SONG", "INST.SHARED"), ids=(150, *range(158, 169), 151, 152, 153, 154)):
    for v in variants:
        (tmp_path / v).mkdir(parents=True)
        for i in ids:
            (tmp_path / v / f"MI{i}.NTP#d50008").write_bytes(b"")
    return tmp_path


def test_monkey_islands_readme_comes_out_as_it_was_written_by_hand(tmp_path):
    """The template plus MI's 16 songs give the README that was in config before (commit aa9a537),
    plus the paragraph on looping songs added since (2026-11-11) and the one on real-IIGS volumes
    (the default since 2026-11-16; the INST.REAL.GS trial folder of 2026-11-15 is gone). The
    trials' folders (no-merges, ds2-*) came and went 2026-11-12/13."""
    old = subprocess.run(["git", "show", "aa9a537:config/games/monkey/disk/README.TXT"], cwd=ROOT,
                         capture_output=True, text=True)
    if old.returncode:
        pytest.skip("git history not available")
    facts = dr.song_facts(stage(tmp_path), "MI")
    assert (facts["songs"], facts["first"], facts["last"], facts["gaps"]) == ("16", "MI150", "MI168", "GAP.13")
    loops = ("Songs that loop in the game loop here too, from the start, for as\n"
             "long as they play; the others play once and stop.\n\n")
    shared = ("identical in every file. That is what a game needs:\n               load the instruments into sound RAM once, then load\n               only each song's notes. The sound RAM is split among\n               the instruments of all the songs, so samples are\n               shorter and coarser.\n", "identical in every file. A game could then load the\n               instruments into sound RAM once and only each song's\n               notes after that, but only with a player that keeps\n               them there between songs; whether that is worth it is\n               still open. The sound RAM is split among the\n               instruments of all the songs, so samples are shorter\n               and coarser.\n")            # 2026-11-13: whether a game wants the shared set is open
    real_gs = ("These files' volumes are set for a real IIGS. The real sound chip\n"
               "plays quiet volumes far quieter than emulators do, so soft parts\n"
               "nearly vanish; the volumes here are raised to bring them back to the\n"
               "levels the MT-32 played them at. In an emulator, the soft parts come\n"
               "out too loud.\n\n"   # the default since 2026-11-16
               "The instruments are sampled from the MT-32 without the faint reverb\n"
               "its recordings otherwise carry, so drum and note tails end where\n"
               "the instrument does.\n\n"   # dry renders, the default since 2026-11-22
               "In INST.PER.SONG, a decaying sound whose tone changes as it fades\n"
               "may be stored whole, as one long sample, instead of an attack and a\n"
               "loop.\n\n")   # long one-shots, MI1's inst-per-song since 2026-11-29
    trials = ("VEL.PER.SONG   As INST.PER.SONG, but each instrument is sampled at\n"
              "               the loudness the song plays it at, not at a fixed one:\n"
              "               the MT-32's tone changes with how hard a note is\n"
              "               struck. A trial.\n\n")
    want = (old.stdout.replace(*shared).replace("The file names (", loops + "The file names (")
            .replace("and coarser.\n\n", "and coarser.\n\n" + trials + real_gs, 1)
            .replace("built two ways:", "built in several ways:"))
    assert dr.render(TEMPLATE.read_text(), facts) == want


def test_placeholders_follow_p8_trees_rule():
    """Entries 13, 26, 39, ... of a folder, counting its subfolders first."""
    assert dr.gap_names(0, 12) == [] and dr.gap_names(0, 13) == ["GAP.13"]
    assert dr.gap_names(0, 16) == ["GAP.13"] and dr.gap_names(0, 25) == ["GAP.13", "GAP.26"]
    assert dr.gap_names(2, 11) == ["GAP.13"]                       # 2 folders + 10 files, then the gap


def test_a_short_folder_drops_the_placeholder_sentence(tmp_path):
    facts = dr.song_facts(stage(tmp_path, ids=(1, 2, 3)), "MI")
    text = dr.render(TEMPLATE.read_text(), facts)
    assert "GAP" not in text and "[[" not in text and "{" not in text
    assert "/SONGS holds the same 3 songs built in several ways:" in text
    assert text.rstrip().endswith("The file names (MI1 to MI3) are the game's sound numbers.")
    assert max(len(l) for l in text.splitlines()) <= dr.WIDTH


def test_several_placeholders_read_as_a_sentence(tmp_path):
    facts = dr.song_facts(stage(tmp_path, ids=range(100, 130)), "MI")
    assert facts["gaps"] == "Each of GAP.13 and GAP.26" and facts["gap_list"] == ["GAP.13", "GAP.26"]
    text = dr.render(TEMPLATE.read_text(), facts)
    assert "numbers. Each of GAP.13 and GAP.26 is a placeholder that" in " ".join(text.split())
    assert max(len(l) for l in text.splitlines()) <= dr.WIDTH


def test_template_rules():
    t = "# a comment\nTitle\n=====\n\nOne {x} two{y}[[ three {y}]].\n\n   indented {x}\n"
    assert dr.render(t, {"x": "X", "y": ""}) == "Title\n=====\n\nOne X two.\n\n   indented X\n"
    with pytest.raises(ValueError, match="unknown template fields: z"):
        dr.render("{z}", {})


def test_staged_songs_must_match_across_variants_and_be_song_files(tmp_path):
    stage(tmp_path / "a", variants=("A",), ids=(1, 2))
    stage(tmp_path / "a", variants=("B",), ids=(1,))
    with pytest.raises(ValueError, match="different songs"):
        dr.song_facts(tmp_path / "a", "MI")
    stage(tmp_path / "b", variants=("A",), ids=(1,))
    (tmp_path / "b/A/GAP.13#040000").write_bytes(b"")
    with pytest.raises(ValueError, match="not a song file"):
        dr.song_facts(tmp_path / "b", "MI")
