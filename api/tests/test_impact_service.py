import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from tessa_api.schemas.bundle import Feature
from tessa_api.schemas.code_globs import MAX_CODE_GLOB_CHARS, MAX_CODE_GLOBS, code_glob_problem
from tessa_api.services.impact import (
    CandidateScenario,
    choose_scenarios,
    compile_glob,
    feature_claims,
    glob_matches,
    map_paths,
    normalise_paths,
)


def feature(feature_id: str, code: Any = None) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": feature_id,
        "area": "Billing",
        "kind": "read",
        "description": "Shows the invoices of a guest",
    }
    if code is not None:
        entry["code"] = code
    return entry


def candidate(title: str, feature_id: str, smoke: bool) -> CandidateScenario:
    return CandidateScenario(id=uuid.uuid4(), feature_id=feature_id, smoke=smoke, title=title)


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("app/rooms.py", "app/rooms.py", True),
        ("app/rooms.py", "app/rooms.pyc", False),
        ("app/rooms.py", "App/rooms.py", False),
        ("app/billing/**", "app/billing/invoice.py", True),
        ("app/billing/**", "app/billing/deep/er/invoice.py", True),
        ("app/billing/**", "app/billingx/invoice.py", False),
        ("app/billing/**", "lib/app/billing/invoice.py", False),
        ("**", "anything/at/all.txt", True),
        ("**/*.sql", "db/migrations/0001.sql", True),
        ("**/*.sql", "init.sql", True),
        ("**/*.sql", "db/migrations/0001.py", False),
        ("app/*/models.py", "app/rooms/models.py", True),
        ("app/*/models.py", "app/rooms/deep/models.py", False),
        ("app/*.py", "app/rooms.py", True),
        ("app/*.py", "app/sub/rooms.py", False),
        ("app/room?.py", "app/rooms.py", True),
        ("app/room?.py", "app/room.py", False),
        ("app/room?.py", "app/rooms/x.py", False),
        ("app/**/routes/*.py", "app/routes/a.py", True),
        ("app/**/routes/*.py", "app/v1/v2/routes/a.py", True),
        ("app/**/routes/*.py", "app/v1/routes/a/b.py", False),
        ("*a*a*a*a*a*a*a*b", "a" * 400, False),
        ("a.b+c(1)", "a.b+c(1)", True),
        ("a.b+c(1)", "aXb+c(1)", False),
        ("src/[ab]/x.py", "src/a/x.py", False),
        ("src/[ab]/x.py", "src/[ab]/x.py", True),
    ],
)
def test_a_glob_matches_whole_paths_with_three_wildcards(
    pattern: str, path: str, expected: bool
) -> None:
    assert glob_matches(pattern, path) is expected


def test_a_pattern_that_is_not_safe_never_matches() -> None:
    assert glob_matches("../secrets/**", "../secrets/key") is False
    assert glob_matches("/etc/**", "/etc/passwd") is False


@pytest.mark.parametrize(
    "pattern",
    [
        "",
        " app/rooms.py",
        "/app/rooms.py",
        "~/app/rooms.py",
        "C:/app/rooms.py",
        "app\\rooms.py",
        "app/../rooms.py",
        "../rooms.py",
        "./app/rooms.py",
        "app//rooms.py",
        "app/billing/",
        "app/\x00rooms.py",
        "a" * (MAX_CODE_GLOB_CHARS + 1),
    ],
)
def test_a_code_pattern_must_be_a_clean_relative_path(pattern: str) -> None:
    assert code_glob_problem(pattern) is not None


@pytest.mark.parametrize(
    "pattern", ["app/billing/**", "app/routes/rooms.py", "**/*.sql", "a" * MAX_CODE_GLOB_CHARS]
)
def test_a_relative_pattern_is_accepted(pattern: str) -> None:
    assert code_glob_problem(pattern) is None


def test_the_feature_takes_code_patterns_and_defaults_to_none() -> None:
    assert Feature.model_validate(feature("billing.invoices")).code == []
    code = ["app/billing/**", "app/routes/rooms.py"]
    assert Feature.model_validate(feature("billing.invoices", code)).code == code


def test_the_feature_refuses_absolute_traversing_and_too_many_patterns() -> None:
    for bad in (["/etc/passwd"], ["../x"], [""], ["x" * (MAX_CODE_GLOB_CHARS + 1)]):
        with pytest.raises(ValidationError):
            Feature.model_validate(feature("billing.invoices", bad))
    with pytest.raises(ValidationError):
        Feature.model_validate(
            feature("billing.invoices", [f"app/{index}/**" for index in range(MAX_CODE_GLOBS + 1)])
        )


def test_claims_keep_manifest_order_and_skip_features_without_patterns() -> None:
    manifest = {
        "features": [
            feature("b.second", ["app/b/**"]),
            feature("a.none"),
            feature("c.empty", []),
            feature("d.bad", ["/abs", "..", 4]),
            feature("e.dup", ["x/**", "x/**"]),
            feature("b.second", ["other/**"]),
            "not a feature",
        ]
    }
    claims = feature_claims(manifest)
    assert [claim.feature_id for claim in claims] == ["b.second", "e.dup"]
    assert [glob.pattern for glob in claims[1].globs] == ["x/**"]
    assert feature_claims(None) == []
    assert feature_claims({"features": "nope"}) == []


def test_paths_are_mapped_to_each_feature_that_claims_them() -> None:
    claims = feature_claims(
        {
            "features": [
                feature("rooms.list", ["app/rooms/**", "app/routes/rooms.py"]),
                feature("billing.invoices", ["app/billing/**", "app/rooms/pricing.py"]),
                feature("auth.login", ["app/auth.py"]),
            ]
        }
    )
    mapping = map_paths(
        claims,
        [
            "app/rooms/pricing.py",
            "app/billing/invoice.py",
            "README.md",
            "app/routes/rooms.py",
            "docs/rooms/app/rooms/x",
        ],
    )
    assert mapping.matched == {
        "rooms.list": ["app/rooms/pricing.py", "app/routes/rooms.py"],
        "billing.invoices": ["app/rooms/pricing.py", "app/billing/invoice.py"],
    }
    assert mapping.unmapped == ["README.md", "docs/rooms/app/rooms/x"]


def test_nothing_is_claimed_when_no_feature_matches() -> None:
    claims = feature_claims({"features": [feature("rooms.list", ["app/rooms/**"])]})
    mapping = map_paths(claims, ["README.md", "app/other.py"])
    assert mapping.matched == {}
    assert mapping.unmapped == ["README.md", "app/other.py"]


def test_paths_are_trimmed_and_listed_once() -> None:
    assert normalise_paths([" a.py ", "./a.py", "b/c.py", "", "  ", "a.py", "././d.py"]) == [
        "a.py",
        "b/c.py",
        "d.py",
    ]


def test_smoke_scenarios_come_first_then_manifest_order_then_title() -> None:
    second_smoke = candidate("z smoke", "b.second", True)
    first_smoke = candidate("y smoke", "a.first", True)
    first_other = candidate("a other", "a.first", False)
    second_other_a = candidate("a other", "b.second", False)
    second_other_b = candidate("b other", "b.second", False)
    chosen = choose_scenarios(
        [second_other_b, second_other_a, first_other, second_smoke, first_smoke],
        ["a.first", "b.second"],
        10,
    )
    assert chosen == [first_smoke, second_smoke, first_other, second_other_a, second_other_b]


def test_the_limit_cuts_the_list_after_the_ordering() -> None:
    smoke = candidate("s", "b.second", True)
    others = [candidate(f"o{index}", "a.first", False) for index in range(5)]
    assert choose_scenarios([*others, smoke], ["a.first", "b.second"], 3) == [
        smoke,
        others[0],
        others[1],
    ]


def test_a_compiled_glob_keeps_its_source() -> None:
    glob = compile_glob("app/**/x?.py")
    assert glob.pattern == "app/**/x?.py"
    assert glob.matches("app/a/b/x1.py")
