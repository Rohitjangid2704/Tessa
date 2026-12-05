import re
from typing import Annotated

from pydantic import AfterValidator, Field

MAX_CODE_GLOBS = 20
MAX_CODE_GLOB_CHARS = 200
MAX_CHANGED_PATHS = 2000
MAX_CHANGED_PATH_CHARS = 500
DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


def code_glob_problem(pattern: str) -> str | None:
    if not pattern or pattern != pattern.strip():
        return "A code pattern must not be empty or start or end with a space"
    if len(pattern) > MAX_CODE_GLOB_CHARS:
        return f"A code pattern may hold {MAX_CODE_GLOB_CHARS} characters at most"
    if any(ord(char) < 32 or ord(char) == 127 for char in pattern):
        return "A code pattern must not contain control characters"
    if "\\" in pattern:
        return "A code pattern uses forward slashes, as git prints paths"
    if pattern.startswith(("/", "~")) or DRIVE_PREFIX.match(pattern):
        return "A code pattern is relative to the repository root, never an absolute path"
    segments = pattern.split("/")
    if "" in segments:
        return (
            "A code pattern must not have an empty path segment (a leading, trailing or doubled "
            "slash); write dir/** to match a directory"
        )
    if ".." in segments or "." in segments:
        return "A code pattern must not contain a . or .. segment"
    return None


def check_code_glob(pattern: str) -> str:
    problem = code_glob_problem(pattern)
    if problem is not None:
        raise ValueError(problem)
    return pattern


CodeGlob = Annotated[
    str,
    Field(min_length=1, max_length=MAX_CODE_GLOB_CHARS),
    AfterValidator(check_code_glob),
]
