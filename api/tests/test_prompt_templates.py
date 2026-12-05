import hashlib
import importlib.util
import re
from collections.abc import AsyncIterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import delete, inspect, select, update
from sqlalchemy.exc import IntegrityError

from tessa_api.db.models import PromptTemplateRow
from tessa_api.schemas.enums import PromptTemplateName
from tessa_api.services.prompt_composer import template_variables
from tests.support import API_ROOT

PROMPTS_DIRECTORY = API_ROOT / "prompts"
MIGRATIONS_DIRECTORY = API_ROOT / "alembic" / "versions"
MIGRATION_PATH = MIGRATIONS_DIRECTORY / "0004_seed_prompt_templates.py"
SEEDING_MIGRATIONS = (
    "0004_seed_prompt_templates",
    "0011_seed_explain_template",
    "0012_seed_author_template",
    "0015_seed_mutants_hooks_templates",
    "0017_seed_discovery_v2_template",
    "0020_seed_propose_template",
    "0022_seed_discovery_v3_template",
    "0023_seed_discovery_v4_template",
    "0024_seed_propose_v2_template",
    "0025_seed_author_v2_template",
    "0034_seed_discovery_v5_template",
    "0037_seed_author_v3_template",
    "0038_seed_propose_v3_template",
    "0039_seed_discovery_v6_template",
)
SHIPPED_VERSIONS = {
    ("author", 1),
    ("author", 2),
    ("author", 3),
    ("discovery", 1),
    ("discovery", 2),
    ("discovery", 3),
    ("discovery", 4),
    ("discovery", 5),
    ("discovery", 6),
    ("explain", 1),
    ("fixup", 1),
    ("hooks", 1),
    ("mutants", 1),
    ("propose", 1),
    ("propose", 2),
    ("propose", 3),
}
CURRENT_VERSIONS = {
    "author": 3,
    "discovery": 6,
    "explain": 1,
    "fixup": 1,
    "hooks": 1,
    "mutants": 1,
    "propose": 3,
}
UNSHIPPED_DISCOVERY_VERSION = 6
UNFILLED_PIN = "SHA256_TO_FILL"
LINE_FEED = chr(10)
CARRIAGE_RETURN_LINE_FEED = chr(13) + chr(10)
TEMPLATE_FILE_NAME = re.compile(r"^(?P<name>[a-z]+)\.v(?P<version>[1-9][0-9]*)\.md$")

SHIPPED_FILES = {
    path.name.split(".")[0]: path
    for path in sorted(PROMPTS_DIRECTORY.glob("*.md"))
    if path.name.endswith(".v1.md")
}


def shipped_text(name: str) -> str:
    return SHIPPED_FILES[name].read_bytes().decode("utf-8")


def shipped_version_text(name: str, version: int) -> str:
    return (PROMPTS_DIRECTORY / f"{name}.v{version}.md").read_bytes().decode("utf-8")


def load_module(path: Path) -> ModuleType:
    specification = importlib.util.spec_from_file_location(f"seed_{path.stem}", path)
    assert specification is not None
    assert specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def load_migration() -> ModuleType:
    return load_module(MIGRATION_PATH)


def templates_of(module: ModuleType) -> tuple[Any, ...]:
    shipped: tuple[Any, ...] = getattr(module, "SHIPPED_TEMPLATES", ())
    if shipped:
        return shipped
    return (module.DISCOVERY_V2,)


def seeded_templates() -> list[tuple[ModuleType, Any]]:
    seeded: list[tuple[ModuleType, Any]] = []
    for stem in SEEDING_MIGRATIONS:
        module = load_module(MIGRATIONS_DIRECTORY / f"{stem}.py")
        seeded.extend((module, template) for template in templates_of(module))
    return seeded


def template_files() -> dict[tuple[str, int], Path]:
    files: dict[tuple[str, int], Path] = {}
    for path in sorted(PROMPTS_DIRECTORY.iterdir()):
        match = TEMPLATE_FILE_NAME.match(path.name)
        assert match is not None, f"{path.name} is not named <template>.v<version>.md"
        files[(match.group("name"), int(match.group("version")))] = path
    return files


def test_every_template_file_is_named_after_a_known_template_and_a_version() -> None:
    files = template_files()
    assert set(files) == SHIPPED_VERSIONS
    assert {name for name, _ in files} == {name.value for name in PromptTemplateName}
    assert {name for name, _ in files} == set(CURRENT_VERSIONS)


@pytest.mark.parametrize("key", sorted(SHIPPED_VERSIONS))
def test_template_files_are_lf_utf8_and_end_with_a_newline(key: tuple[str, int]) -> None:
    raw = template_files()[key].read_bytes()
    assert b"\r" not in raw
    assert raw.endswith(b"\n")
    assert not raw.endswith(b"\n\n")
    raw.decode("utf-8")


def test_the_seeding_migrations_pin_the_sha256_of_every_shipped_file() -> None:
    pinned = {
        (template.name, template.version): template.sha256 for _, template in seeded_templates()
    }
    assert set(pinned) == set(template_files())
    for (name, version), digest in pinned.items():
        text = shipped_version_text(name, version)
        actual = hashlib.sha256(text.encode("utf-8")).hexdigest()
        assert digest != UNFILLED_PIN, (
            f"{name} v{version}: the sha256 pin in its seeding migration is still {UNFILLED_PIN}; "
            f"replace it with {actual}"
        )
        assert actual == digest, (
            f"{name} v{version} changed after it shipped: restore it, or ship a new version "
            "with a migration that flips is_current"
        )


def test_the_seeding_migrations_declare_the_placeholders_each_file_uses() -> None:
    for _, template in seeded_templates():
        text = shipped_version_text(template.name, template.version)
        assert list(template.variables) == template_variables(text), template.name


def test_the_new_versions_are_chained_after_the_discovery_v3_migration() -> None:
    chain = [
        ("0023_seed_discovery_v4_template", "0023", "0022"),
        ("0024_seed_propose_v2_template", "0024", "0023"),
        ("0025_seed_author_v2_template", "0025", "0024"),
        ("0034_seed_discovery_v5_template", "0034", "0033"),
        ("0037_seed_author_v3_template", "0037", "0036"),
        ("0038_seed_propose_v3_template", "0038", "0037"),
        ("0039_seed_discovery_v6_template", "0039", "0038"),
    ]
    for stem, revision, down_revision in chain:
        module = load_module(MIGRATIONS_DIRECTORY / f"{stem}.py")
        assert (module.revision, module.down_revision) == (revision, down_revision), stem


def test_discovery_v5_adds_the_testability_section_and_keeps_the_placeholders() -> None:
    v4 = shipped_version_text("discovery", 4)
    v5 = shipped_version_text("discovery", 5)
    assert template_variables(v5) == template_variables(v4)
    assert v5.count("{{") == v4.count("{{")
    assert "testability" not in v4
    for wanted in (
        "## Testability",
        "`no_accessible_name`",
        "`brittle_selector`",
        "`no_stable_id`",
        "<component>-<element>-<role>",
        "Do not edit the code.",
    ):
        assert wanted in v5, wanted


def test_discovery_v6_adds_the_code_globs_and_keeps_the_placeholders() -> None:
    v5 = shipped_version_text("discovery", 5)
    v6 = shipped_version_text("discovery", 6)
    assert template_variables(v6) == template_variables(v5)
    assert v6.count("{{") == v5.count("{{")
    assert "- code (inside a feature" not in v5
    for wanted in (
        "- code (inside a feature, optional, at most 20 entries)",
        "`app/billing/**`",
        "Never write an absolute path",
        "leave `code`",
    ):
        assert wanted in v6, wanted


def test_author_v3_adds_the_exact_checks_and_keeps_the_placeholders() -> None:
    v2 = shipped_version_text("author", 2)
    v3 = shipped_version_text("author", 3)
    assert template_variables(v3) == template_variables(v2)
    assert v3.count("{{") == v2.count("{{")
    assert "## Exact checks" not in v2
    for wanted in (
        "## Exact checks",
        "`within`",
        "never `equals`",
        "check: oracle",
        "oracle: stuck_bookings",
        "BREAK the rule",
        "`${case.<column>}`",
        "min_rate: 0.95",
        "seed_file: seeds/cases.csv",
    ):
        assert wanted in v3, wanted


def test_propose_v3_adds_the_history_and_keeps_the_v2_placeholders() -> None:
    v2 = shipped_version_text("propose", 2)
    v3 = shipped_version_text("propose", 3)
    v2_names = template_variables(v2)
    assert v2_names[-2:] == ["ANSWERS_BLOCK", "VOCABULARY"]
    assert template_variables(v3) == [*v2_names[:-2], "HISTORY", *v2_names[-2:]]
    assert v3.count("{{{{") == v2.count("{{{{")
    assert "HISTORY" not in v2_names
    for wanted in (
        "## What Tessa already knows",
        "`recent_failure`",
        "`flaky`",
        "`surviving_mutant`",
        "`no_scenario`",
        "Never invent a feature id",
        "MUST get an item",
    ):
        assert wanted in v3, wanted


def test_a_migration_with_an_unfilled_pin_names_the_digest_to_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = load_module(MIGRATIONS_DIRECTORY / "0023_seed_discovery_v4_template.py")
    text = shipped_version_text("discovery", 4)
    (tmp_path / "discovery.v4.md").write_bytes(text.encode("utf-8"))
    monkeypatch.setattr(module, "PROMPTS_DIRECTORY", tmp_path)
    unfilled = module.ShippedTemplate("discovery", 4, UNFILLED_PIN, ())
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    with pytest.raises(RuntimeError, match=f"not filled in yet.*{digest}"):
        module.read_shipped_text(unfilled)


def test_the_migration_refuses_a_changed_shipped_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    migration = load_migration()
    (tmp_path / "discovery.v1.md").write_bytes(b"changed")
    monkeypatch.setattr(migration, "PROMPTS_DIRECTORY", tmp_path)
    with pytest.raises(RuntimeError, match="changed after it shipped"):
        migration.read_shipped_text(migration.SHIPPED_TEMPLATES[0])


def test_every_seeding_migration_normalises_windows_line_endings_before_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for module, template in seeded_templates():
        text = shipped_version_text(template.name, template.version)
        crlf = text.replace(LINE_FEED, CARRIAGE_RETURN_LINE_FEED)
        (tmp_path / template.path.name).write_bytes(crlf.encode("utf-8"))
        monkeypatch.setattr(module, "PROMPTS_DIRECTORY", tmp_path)
        assert module.read_shipped_text(template) == text


TemplateRows = list[dict[str, Any]]
TEMPLATE_ATTRIBUTES = tuple(attribute.key for attribute in inspect(PromptTemplateRow).column_attrs)


async def template_rows(app: FastAPI) -> TemplateRows:
    async with app.state.session_factory() as session:
        rows = (await session.scalars(select(PromptTemplateRow))).all()
        return [{key: getattr(row, key) for key in TEMPLATE_ATTRIBUTES} for row in rows]


async def restore_template_rows(app: FastAPI, rows: TemplateRows) -> None:
    async with app.state.session_factory() as session:
        await session.execute(delete(PromptTemplateRow))
        session.add_all(PromptTemplateRow(**values) for values in rows)
        await session.commit()


@pytest.fixture
async def restore_shipped_templates(db_app: FastAPI) -> AsyncIterator[None]:
    rows = await template_rows(db_app)
    yield
    await restore_template_rows(db_app, rows)


@pytest.mark.integration
async def test_template_files_match_the_database_rows(db_app: FastAPI) -> None:
    async with db_app.state.session_factory() as session:
        rows = (await session.scalars(select(PromptTemplateRow))).all()
    stored = {(row.name.value, row.version): row for row in rows}
    files = template_files()
    assert set(stored) == set(files)
    for (name, version), path in files.items():
        row = stored[(name, version)]
        assert row.text == path.read_bytes().decode("utf-8"), f"{path.name} differs from its row"
        assert row.variables == template_variables(row.text)
        assert row.is_current is (CURRENT_VERSIONS[name] == version), path.name


@pytest.mark.integration
async def test_exactly_one_version_per_template_is_current(db_app: FastAPI) -> None:
    async with db_app.state.session_factory() as session:
        rows = (await session.scalars(select(PromptTemplateRow))).all()
    current = {row.name.value: row.version for row in rows if row.is_current}
    assert current == CURRENT_VERSIONS


@pytest.mark.integration
@pytest.mark.usefixtures("restore_shipped_templates")
async def test_a_second_current_version_of_one_template_is_rejected_by_the_database(
    db_app: FastAPI,
) -> None:
    async with db_app.state.session_factory() as session:
        session.add(
            PromptTemplateRow(
                name=PromptTemplateName.discovery,
                version=UNSHIPPED_DISCOVERY_VERSION,
                text="v5",
                variables=[],
                is_current=True,
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()


@pytest.mark.integration
@pytest.mark.usefixtures("restore_shipped_templates")
async def test_a_new_version_flips_is_current_without_touching_the_shipped_rows(
    db_app: FastAPI,
) -> None:
    async with db_app.state.session_factory() as session:
        await session.execute(
            update(PromptTemplateRow)
            .where(PromptTemplateRow.name == PromptTemplateName.discovery)
            .values(is_current=False)
        )
        session.add(
            PromptTemplateRow(
                name=PromptTemplateName.discovery,
                version=UNSHIPPED_DISCOVERY_VERSION,
                text="v5",
                variables=[],
                is_current=True,
            )
        )
        await session.commit()
    async with db_app.state.session_factory() as session:
        shipped = (
            await session.scalars(
                select(PromptTemplateRow)
                .where(
                    PromptTemplateRow.name == PromptTemplateName.discovery,
                    PromptTemplateRow.version != UNSHIPPED_DISCOVERY_VERSION,
                )
                .order_by(PromptTemplateRow.version)
            )
        ).all()
    assert [row.version for row in shipped] == [1, 2, 3, 4, 5]
    for row in shipped:
        assert row.text == shipped_version_text("discovery", row.version)
        assert row.is_current is False
