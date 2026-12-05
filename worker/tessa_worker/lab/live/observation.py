from collections.abc import Sequence

from tessa_worker.grading.evidence import redact_secrets

OBSERVATION_MAX_CHARS = 20_000
NOTE_MAX_CHARS = 300
CUT_MARKER = "[... page cut ...]"
NOTES_HEADER = "## notes from Tessa's checks"
MIN_PAGE_CHARS = 1_000


def cut_at_line(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    marker_room = len(CUT_MARKER) + 1
    head = text[: max(limit - marker_room, 0)]
    line_end = head.rfind("\n")
    if line_end > 0:
        head = head[:line_end]
    return f"{head}\n{CUT_MARKER}"


def notes_block(notes: Sequence[str]) -> str:
    if not notes:
        return ""
    lines = [f"- {' '.join(note.split())[:NOTE_MAX_CHARS]}" for note in notes]
    return "\n\n" + NOTES_HEADER + "\n" + "\n".join(lines)


def observation_of(page_text: str, notes: Sequence[str], cap: int = OBSERVATION_MAX_CHARS) -> str:
    block = notes_block(notes)
    room = max(cap - len(block), MIN_PAGE_CHARS)
    return cut_at_line(redact_secrets(page_text), room) + redact_secrets(block)
