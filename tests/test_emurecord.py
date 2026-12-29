"""migs.emurecord: reading SenseiPlay's text screen, and the disk's folder names."""
from migs import emurecord


def row(text: str, inverse: bool = False, cols: int = 80) -> bytes:
    """One 80-column text row with `text` in the list box's name column (normal or inverse)."""
    cells = bytearray(b"\xa0" * cols)
    for i, ch in enumerate(text):
        c = ord(ch)
        cells[40 + i] = (c - 0x40 if 0x40 <= c < 0x60 else c) if inverse else c | 0x80
    return bytes(cells)


def test_the_highlighted_entry_is_the_one_in_inverse():
    screen = row("MI150.NTP") + row("MI151.NTP", inverse=True) + row("MI152.NTP")
    assert emurecord.highlighted(screen.hex()) == "MI151.NTP"


def test_no_entry_is_highlighted_on_a_screen_without_inverse():
    screen = row("MI150.NTP") + row("SONGS")
    assert emurecord.highlighted(screen.hex()) is None


def test_screen_chars_read_normal_and_inverse_letters_and_digits():
    assert [emurecord.screen_char(b) for b in (0xCD, 0x0D, 0xB1, 0x31, 0x2E)] == ["M", "M", "1", "1", "."]


def test_a_variant_folder_is_its_prodos_name():
    assert emurecord.folder_name("inst-per-song") == "INST.PER.SONG"


def test_a_large_file_size_beside_the_highlighted_name_doesnt_hide_it():
    # MI160.NTP, 142,990 bytes: its size reaches the list box's column 62, in normal video
    screen = bytearray(row("MI160.NTP", inverse=True))
    screen[56:63] = bytes(ord(c) | 0x80 for c in "142,990")
    assert emurecord.highlighted(bytes(screen).hex()) == "MI160.NTP"


def test_the_crop_leaves_out_rows_the_border_doesnt_fill():
    import numpy as np
    a = np.full((720, 1280, 3), 16, np.uint8)
    a[26:682, 167:1114] = (34, 34, 255)
    a[679:682, 1054:1114] = 16              # GSSquared's last rows stop short
    a[26:682, 166] = (30, 30, 120)          # a blended edge
    a[300:400, 300:900] = 255               # text
    assert emurecord.border_box(a) == (946, 652, 167, 26)
