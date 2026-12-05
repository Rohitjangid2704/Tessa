from typing import Any

import pytest

from tessa_api.services.bundle_watch import (
    DEFAULT_WATCH_GLOBS,
    MAX_GLOB_LENGTH,
    MAX_MANIFEST_GLOBS,
    globs_of,
    manifest_globs,
    usable_commit,
    usable_glob,
)


def test_the_defaults_cover_routes_migrations_and_schemas() -> None:
    assert DEFAULT_WATCH_GLOBS == (
        "**/migrations/**",
        "**/alembic/**",
        "**/routes/**",
        "**/routers/**",
        "**/api/**",
        "**/urls.py",
        "**/controllers/**",
        "openapi.json",
        "**/openapi*.json",
        "**/schema.prisma",
        "**/*.sql",
    )


@pytest.mark.parametrize(
    "value",
    ["src/rooms/**", " src/rooms/*.py ", "app\\routes\\rooms.py"],
)
def test_a_path_pattern_is_usable(value: str) -> None:
    glob = usable_glob(value)
    assert glob is not None
    assert "\\" not in glob
    assert glob == glob.strip()


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        "/etc/passwd",
        ":(top)src",
        "--output=x",
        "../secrets/**",
        "src/../../x",
        "src/\nrooms",
        "a" * (MAX_GLOB_LENGTH + 1),
        7,
        None,
        {"a": "b"},
    ],
)
def test_an_unsafe_or_malformed_pattern_is_dropped(value: object) -> None:
    assert usable_glob(value) is None


def test_a_single_string_and_a_list_both_give_patterns() -> None:
    assert globs_of("src/rooms/**") == ["src/rooms/**"]
    assert globs_of(["src/a/**", 3, "../x", "src/b/**"]) == ["src/a/**", "src/b/**"]
    assert globs_of(None) == []
    assert globs_of({"a": 1}) == []


def test_patterns_come_from_the_code_of_features_and_the_source_of_interfaces() -> None:
    manifest: dict[str, Any] = {
        "interfaces": [{"id": "api", "source": "backend/app/**"}, {"id": "browser"}],
        "features": [
            {"id": "rooms.list", "code": ["backend/rooms/**", "backend/shared/**"]},
            {"id": "rooms.get", "code": "backend/rooms/**"},
            {"id": "rooms.edit"},
        ],
    }
    assert manifest_globs(manifest) == [
        "backend/rooms/**",
        "backend/shared/**",
        "backend/app/**",
    ]


def test_a_manifest_pattern_that_repeats_a_default_is_left_out() -> None:
    manifest: dict[str, Any] = {"features": [{"id": "a", "code": ["**/routes/**", "src/a/**"]}]}
    assert manifest_globs(manifest) == ["src/a/**"]


def test_a_manifest_without_hints_or_with_odd_sections_gives_nothing() -> None:
    assert manifest_globs(None) == []
    assert manifest_globs({}) == []
    assert manifest_globs({"features": "x", "interfaces": [1, "a", {"source": 5}]}) == []


def test_the_manifest_patterns_are_capped() -> None:
    features = [{"id": f"f{index}", "code": f"src/f{index}/**"} for index in range(300)]
    assert len(manifest_globs({"features": features})) == MAX_MANIFEST_GLOBS


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("3f2a9c1", "3f2a9c1"),
        ("3f2a9c1d4e5b6a7c8d9e0f1a2b3c4d5e6f7a8b9c", "3f2a9c1d4e5b6a7c8d9e0f1a2b3c4d5e6f7a8b9c"),
        ("3F2A9C1", None),
        ("HEAD", None),
        ("abc12", None),
        ("-n 5 3f2a9c1", None),
        ("3f2a9c1\n", None),
        (None, None),
        (1234567, None),
    ],
)
def test_only_a_plain_hex_commit_is_returned(value: object, expected: str | None) -> None:
    assert usable_commit(value) == expected
