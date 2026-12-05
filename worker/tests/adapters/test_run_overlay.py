import uuid
from typing import Any

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import text

from tessa_api.db.models import RunRow
from tessa_api.ids import new_id
from tessa_api.schemas.enums import EnvVarKind, RunKind, RunStatus, RunTrigger
from tessa_api.services.hello import zero_run_counters
from tessa_api.services.preview_runs import decrypt_overlay, encrypt_overlay
from tessa_api.services.vault import Vault, VaultError
from tessa_worker.adapters.auth import (
    EnvironmentValue,
    ResolvedEnvironment,
    apply_run_overlay,
    load_environment,
    load_run_environment,
    load_run_overlay,
)
from tessa_worker.mutation.override import override_environment
from tests.adapters.support import RegisteredTarget, environment_of, minimal_manifest

PREVIEW_TOKEN = "preview-token-value-1"
PREVIEW_DSN = "postgresql://preview:preview-secret-1@db.preview.test:5432/pr42"


def overlay_value(name: str, value: str, kind: EnvVarKind, secret: bool = True) -> EnvironmentValue:
    return EnvironmentValue(name, kind, secret, ("api",), value)


def test_the_overlay_wins_and_the_other_variables_stay() -> None:
    environment = environment_of(UNIT_URL="http://shared.test", STAFF_TOKEN="shared-token")
    merged = apply_run_overlay(
        environment, {"STAFF_TOKEN": overlay_value("STAFF_TOKEN", PREVIEW_TOKEN, EnvVarKind.token)}
    )
    assert merged.require("STAFF_TOKEN") == PREVIEW_TOKEN
    assert merged.require("UNIT_URL") == "http://shared.test"
    assert environment.require("STAFF_TOKEN") == "shared-token"


def test_an_overlay_may_add_a_variable_the_target_has_no_value_for() -> None:
    merged = apply_run_overlay(
        environment_of(UNIT_URL="http://shared.test"),
        {"TRUTH_DB_DSN": overlay_value("TRUTH_DB_DSN", PREVIEW_DSN, EnvVarKind.dsn)},
    )
    assert merged.require("TRUTH_DB_DSN") == PREVIEW_DSN


def test_an_empty_overlay_returns_the_same_environment() -> None:
    environment = environment_of(UNIT_URL="http://shared.test")
    assert apply_run_overlay(environment, {}) is environment


def test_an_overlaid_secret_is_redacted_like_any_other_secret() -> None:
    merged = apply_run_overlay(
        environment_of(UNIT_URL="http://shared.test"),
        {"TRUTH_DB_DSN": overlay_value("TRUTH_DB_DSN", PREVIEW_DSN, EnvVarKind.dsn)},
    )
    assert merged.secrets() == {"TRUTH_DB_DSN": PREVIEW_DSN}
    assert PREVIEW_DSN not in merged.new_redactor().redact_text(f"connect {PREVIEW_DSN} failed")


def test_an_overlaid_url_is_the_one_the_base_url_override_then_replaces() -> None:
    manifest = minimal_manifest()
    environment = ResolvedEnvironment(
        [EnvironmentValue("UNIT_URL", EnvVarKind.url, False, ("api",), "http://shared.test/qa")]
    )
    merged = apply_run_overlay(
        environment,
        {"UNIT_URL": overlay_value("UNIT_URL", "http://other.test/qa", EnvVarKind.url, False)},
    )
    overridden = override_environment(manifest, merged, "https://pr-42.preview.test")
    assert overridden.require("UNIT_URL") == "https://pr-42.preview.test/qa"


def test_the_overlay_round_trips_through_the_vault_and_is_not_stored_in_clear() -> None:
    vault = Vault(SecretStr(Fernet.generate_key().decode()))
    stored = encrypt_overlay(vault, {"TRUTH_DB_DSN": PREVIEW_DSN})
    assert set(stored) == {"TRUTH_DB_DSN"}
    assert "preview-secret-1" not in stored["TRUTH_DB_DSN"]
    assert decrypt_overlay(vault, stored)["TRUTH_DB_DSN"].get_secret_value() == PREVIEW_DSN


def test_an_overlay_cannot_be_read_with_another_vault_key() -> None:
    first = Vault(SecretStr(Fernet.generate_key().decode()))
    second = Vault(SecretStr(Fernet.generate_key().decode()))
    stored = encrypt_overlay(first, {"TRUTH_DB_DSN": PREVIEW_DSN})
    with pytest.raises(VaultError):
        decrypt_overlay(second, stored)


async def add_run(registered: RegisteredTarget, overlay: dict[str, str] | None) -> uuid.UUID:
    run_id = new_id()
    stored: dict[str, Any] | None = (
        None if overlay is None else dict(encrypt_overlay(registered.vault, overlay))
    )
    async with registered.session_factory() as session:
        session.add(
            RunRow(
                id=run_id,
                kind=RunKind.suite,
                target_id=registered.target_id,
                bundle_id=registered.bundle_id,
                status=RunStatus.queued,
                trigger=RunTrigger.manual,
                config_snapshot={},
                environment_overlay=stored,
                budget={"max_usd": 1.0, "max_minutes": 1},
                counters=zero_run_counters().model_dump(mode="json"),
                workflow_id=f"execute-run-{run_id}",
                created_by=registered.user_id,
            )
        )
        await session.commit()
    return run_id


async def test_a_run_environment_takes_the_overlay_and_keeps_the_kind_of_the_variable(
    registered: RegisteredTarget,
) -> None:
    run_id = await add_run(registered, {"MANAGER_TOKEN": PREVIEW_TOKEN})
    async with registered.session_factory() as session:
        environment = await load_run_environment(
            session, registered.vault, registered.target_id, run_id
        )
    changed = environment.get("MANAGER_TOKEN")
    assert changed is not None
    assert (changed.value, changed.kind, changed.secret) == (
        PREVIEW_TOKEN,
        EnvVarKind.token,
        True,
    )
    original = registered.environment.get("MANAGER_TOKEN")
    assert original is not None
    assert changed.interface_ids == original.interface_ids
    assert environment.require("ADMIN_TOKEN") == registered.environment.require("ADMIN_TOKEN")


async def test_a_run_without_an_overlay_or_without_a_run_sees_the_target_environment(
    registered: RegisteredTarget,
) -> None:
    run_id = await add_run(registered, None)
    async with registered.session_factory() as session:
        plain = await load_run_environment(session, registered.vault, registered.target_id, None)
        without = await load_run_environment(
            session, registered.vault, registered.target_id, run_id
        )
        unknown = await load_run_environment(
            session, registered.vault, registered.target_id, uuid.uuid4()
        )
        assert await load_run_overlay(session, registered.vault, run_id) == {}
    for environment in (plain, without, unknown):
        assert environment.require("MANAGER_TOKEN") == registered.environment.require(
            "MANAGER_TOKEN"
        )


async def test_an_overlay_for_a_variable_with_no_target_value_keeps_its_declared_metadata(
    registered: RegisteredTarget,
) -> None:
    run_id = await add_run(registered, {"ADMIN_TOKEN": PREVIEW_TOKEN})
    async with registered.session_factory() as session:
        await session.execute(
            text(
                "UPDATE environments SET encrypted_value = NULL "
                "WHERE name = 'ADMIN_TOKEN' AND target_id = :id"
            ),
            {"id": registered.target_id},
        )
        await session.commit()
        plain = await load_environment(session, registered.vault, registered.target_id)
        merged = await load_run_environment(session, registered.vault, registered.target_id, run_id)
    assert plain.get("ADMIN_TOKEN") is None
    added = merged.get("ADMIN_TOKEN")
    assert added is not None
    assert (added.value, added.kind, added.secret) == (PREVIEW_TOKEN, EnvVarKind.token, True)
