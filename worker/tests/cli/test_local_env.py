from pathlib import Path
from typing import Any

import pytest

from tessa_api.schemas.bundle import BundleManifest
from tessa_worker.cli.local_env import (
    LocalEnvironmentError,
    load_local_environment,
    parse_env_text,
)

BASE_MANIFEST: dict[str, Any] = {
    "schema": "http://localhost:8000/schemas/bundle.v1.json",
    "target_token": "tgt_minimal234567abcdefghi",
    "app": {
        "name": "Notes API",
        "summary": "A small notes service with a JSON API.",
        "kind": "api",
        "how_to_run": "uv run uvicorn notes.main:app --port 8080",
    },
    "interfaces": [{"id": "notes_http", "kind": "http", "base_path": "/api"}],
    "roles": [{"id": "anonymous", "level": 0, "description": "Anyone, no login"}],
    "features": [
        {
            "id": "notes.read.list",
            "area": "Notes",
            "kind": "read",
            "description": "List all notes",
            "interfaces": ["notes_http"],
            "roles": ["all"],
            "examples": [
                {
                    "request": {"method": "GET", "path": "/api/notes"},
                    "expected": "A JSON array of notes",
                }
            ],
        }
    ],
    "environment": [
        {
            "name": "NOTES_BASE_URL",
            "kind": "url",
            "secret": False,
            "required": True,
            "interfaces": ["notes_http"],
        },
        {"name": "NOTES_TOKEN", "kind": "token", "required": True},
        {"name": "NOTES_REGION", "kind": "string", "secret": False, "required": False},
        {"name": "TRUTH_DB_DSN", "kind": "dsn", "required": False},
    ],
}
TOKEN = "tok-1234567890-abcdef"
DSN_PASSWORD = "p4ssw0rdXYZ"


def manifest() -> BundleManifest:
    return BundleManifest.model_validate(BASE_MANIFEST)


def env_file_with(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / ".env"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_the_parser_reads_comments_quotes_and_export() -> None:
    text = "\n".join(
        [
            "# a comment",
            "",
            "PLAIN=value",
            "export EXPORTED = spaced",
            'DOUBLE="a b\\n#c"',
            "SINGLE='x # y'",
            "INLINE=abc # trailing",
            "EMPTY=",
            "HASHED=a#b",
        ]
    )
    assert parse_env_text(text) == {
        "PLAIN": "value",
        "EXPORTED": "spaced",
        "DOUBLE": "a b\n#c",
        "SINGLE": "x # y",
        "INLINE": "abc",
        "EMPTY": "",
        "HASHED": "a#b",
    }


def test_the_parser_reports_line_numbers_and_never_the_content() -> None:
    with pytest.raises(LocalEnvironmentError) as raised:
        parse_env_text("GOOD=1\nthis is not valid secretvalue\nBAD='unterminated")
    message = str(raised.value)
    assert "2, 3" in message
    assert "secretvalue" not in message
    assert "unterminated" not in message


def test_values_come_from_the_env_file(tmp_path: Path) -> None:
    env_file = env_file_with(
        tmp_path, "NOTES_BASE_URL=http://localhost:8080", f'NOTES_TOKEN="{TOKEN}"'
    )
    environment = load_local_environment(
        manifest=manifest(), env_file=env_file, process_env={}, base_url=None
    )
    assert environment.require("NOTES_BASE_URL") == "http://localhost:8080"
    token = environment.get("NOTES_TOKEN")
    assert token is not None
    assert token.value == TOKEN
    assert token.secret
    assert environment.get("NOTES_REGION") is None
    assert [value.name for value in environment.urls_for("notes_http")] == ["NOTES_BASE_URL"]


def test_process_environment_wins_over_the_file(tmp_path: Path) -> None:
    env_file = env_file_with(
        tmp_path, "NOTES_BASE_URL=http://localhost:8080", f"NOTES_TOKEN={TOKEN}", "NOTES_REGION=eu"
    )
    environment = load_local_environment(
        manifest=manifest(),
        env_file=env_file,
        process_env={"NOTES_REGION": "us", "UNRELATED": "ignored"},
        base_url=None,
    )
    assert environment.require("NOTES_REGION") == "us"
    assert environment.get("UNRELATED") is None


def test_missing_required_variables_are_listed_by_name_only(tmp_path: Path) -> None:
    env_file = env_file_with(tmp_path, "NOTES_BASE_URL=http://localhost:8080")
    with pytest.raises(LocalEnvironmentError) as raised:
        load_local_environment(
            manifest=manifest(), env_file=env_file, process_env={}, base_url=None
        )
    assert raised.value.missing == ("NOTES_TOKEN",)
    assert "NOTES_TOKEN" in str(raised.value)
    assert "localhost" not in str(raised.value)


def test_a_value_the_platform_would_refuse_is_reported_without_the_value() -> None:
    with pytest.raises(LocalEnvironmentError) as raised:
        load_local_environment(
            manifest=manifest(),
            env_file=None,
            process_env={"NOTES_BASE_URL": "not-a-url", "NOTES_TOKEN": TOKEN},
            base_url=None,
        )
    assert len(raised.value.invalid) == 1
    assert raised.value.invalid[0].startswith("NOTES_BASE_URL")
    assert "not-a-url" not in str(raised.value)


def test_a_missing_env_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(LocalEnvironmentError):
        load_local_environment(
            manifest=manifest(),
            env_file=tmp_path / "absent.env",
            process_env={},
            base_url=None,
        )


def test_the_base_url_replaces_the_origin_of_the_url_variables() -> None:
    environment = load_local_environment(
        manifest=manifest(),
        env_file=None,
        process_env={"NOTES_BASE_URL": "http://localhost:8080", "NOTES_TOKEN": TOKEN},
        base_url="http://127.0.0.1:9000/",
    )
    assert environment.require("NOTES_BASE_URL") == "http://127.0.0.1:9000"


def test_the_base_url_fills_a_url_variable_that_has_no_value() -> None:
    environment = load_local_environment(
        manifest=manifest(),
        env_file=None,
        process_env={"NOTES_TOKEN": TOKEN},
        base_url="http://localhost:3000/",
    )
    assert environment.require("NOTES_BASE_URL") == "http://localhost:3000"


def test_a_base_url_that_is_not_http_is_refused() -> None:
    with pytest.raises(LocalEnvironmentError):
        load_local_environment(
            manifest=manifest(),
            env_file=None,
            process_env={"NOTES_TOKEN": TOKEN},
            base_url="ftp://localhost",
        )


def test_secret_values_never_survive_the_redactor() -> None:
    environment = load_local_environment(
        manifest=manifest(),
        env_file=None,
        process_env={
            "NOTES_BASE_URL": "http://localhost:8080",
            "NOTES_TOKEN": TOKEN,
            "TRUTH_DB_DSN": f"postgresql://qa:{DSN_PASSWORD}@db:5432/app",
        },
        base_url=None,
    )
    redactor = environment.new_redactor()
    redacted = redactor.redact_text(f"Bearer {TOKEN} failed for password {DSN_PASSWORD}")
    assert TOKEN not in redacted
    assert DSN_PASSWORD not in redacted
    assert "${NOTES_TOKEN}" in redacted
    assert "http://localhost:8080" in redactor.redact_text("http://localhost:8080")
