from tessa_api.services.secret_scan import REDACTION
from tessa_worker.lab.live.observation import (
    CUT_MARKER,
    MIN_PAGE_CHARS,
    NOTE_MAX_CHARS,
    NOTES_HEADER,
    cut_at_line,
    notes_block,
    observation_of,
)

HOME = '- link "Home"'
PAGE = "\n".join(f'- button "Item {number}"' for number in range(400))
KEY_BLOCK = "-----BEGIN PRIVATE KEY-----\nabcdef123456\n-----END PRIVATE KEY-----"


def test_a_short_page_is_left_alone() -> None:
    assert cut_at_line(HOME, 100) == HOME


def test_a_long_page_is_cut_at_a_line_end_and_marked() -> None:
    cut = cut_at_line(PAGE, 500)
    assert len(cut) <= 500
    assert cut.endswith(CUT_MARKER)
    body = cut.removesuffix("\n" + CUT_MARKER)
    assert body in PAGE
    assert PAGE[len(body)] == "\n"


def test_the_notes_come_after_the_page_and_are_never_cut() -> None:
    notes = ["console error after the action: boom", "the target answered 500 GET /api/rooms"]
    text = observation_of(PAGE, notes, 2_000)
    assert len(text) <= 2_000
    assert text.endswith("- the target answered 500 GET /api/rooms")
    assert NOTES_HEADER in text
    assert CUT_MARKER in text


def test_a_note_is_one_short_line() -> None:
    block = notes_block(["first line\nsecond line " + "x" * 1_000])
    lines = block.strip().splitlines()
    assert lines[0] == NOTES_HEADER
    assert len(lines) == 2
    assert len(lines[1]) == len("- ") + NOTE_MAX_CHARS


def test_no_notes_adds_nothing() -> None:
    assert notes_block([]) == ""
    assert observation_of(HOME, []) == HOME


def test_the_page_keeps_a_minimum_room_even_with_many_notes() -> None:
    notes = [f"note {number} " + "y" * 200 for number in range(200)]
    text = observation_of(PAGE, notes, 3_000)
    assert text.startswith('- button "Item 0"')
    assert len(text.split(CUT_MARKER)[0]) <= MIN_PAGE_CHARS


def test_secrets_in_the_page_are_redacted() -> None:
    text = observation_of(f'- text: "{KEY_BLOCK}"', [])
    assert "abcdef123456" not in text
    assert REDACTION in text
