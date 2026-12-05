from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from tessa_api.schemas.explore_actions import (
    ClickAction,
    ElementRef,
    ExploreAction,
    NavigateAction,
    TypeAction,
)
from tessa_api.schemas.scenario import SCENARIO_SCHEMA_VERSION
from tessa_worker.adapters.browser_session.actions import (
    ENTER_KEY,
    action_label,
    element_selector,
)

KEY_PREFIX = "live"
KEY_ID_CHARS = 12
FAMILY = "live-sessions"
FOLDER = "scenarios/live/"
TITLE_MAX_CHARS = 200
TITLE_PREFIX = "Live session: "


def scenario_key(session_id: UUID) -> str:
    return f"{KEY_PREFIX}-{session_id.hex[:KEY_ID_CHARS]}"


def scenario_path(key: str) -> str:
    return f"{FOLDER}{key}.yaml"


def scenario_title(goal: str, given: str | None) -> str:
    chosen = " ".join((given or "").split()) or f"{TITLE_PREFIX}{' '.join(goal.split())}"
    return chosen[:TITLE_MAX_CHARS]


def relative_address(url: str) -> str:
    parts = urlsplit(url)
    if not (parts.scheme and parts.netloc):
        return url
    query = f"?{parts.query}" if parts.query else ""
    return f"{parts.path or '/'}{query}"


def target_document(target: ElementRef) -> dict[str, str]:
    if target.index == 0 and target.name:
        return {"role": target.role, "name": target.name}
    return {"selector": element_selector(target)}


def step_documents(action: ExploreAction) -> list[dict[str, Any]]:
    label = action_label(action)
    if isinstance(action, NavigateAction):
        return [
            {
                "adapter": "browser",
                "label": label,
                "action": "goto",
                "url": relative_address(action.url),
            }
        ]
    if isinstance(action, ClickAction):
        return [
            {
                "adapter": "browser",
                "label": label,
                "action": "click",
                "target": target_document(action.target),
            }
        ]
    if isinstance(action, TypeAction):
        steps: list[dict[str, Any]] = [
            {
                "adapter": "browser",
                "label": label,
                "action": "fill",
                "target": target_document(action.target),
                "value": action.text,
            }
        ]
        if action.submit:
            steps.append(
                {
                    "adapter": "browser",
                    "label": label,
                    "action": "press",
                    "target": target_document(action.target),
                    "value": ENTER_KEY,
                }
            )
        return steps
    return []


def scenario_document(
    key: str,
    title: str,
    role: str,
    interface_id: str,
    login_steps: Sequence[Mapping[str, Any]],
    actions: Sequence[ExploreAction],
) -> dict[str, Any]:
    steps = [dict(step) for step in login_steps]
    for action in actions:
        steps.extend(step_documents(action))
    return {
        "schema_version": SCENARIO_SCHEMA_VERSION,
        "id": key,
        "title": title,
        "family": FAMILY,
        "role": role,
        "interface_id": interface_id,
        "from_code": False,
        "proves": [],
        "steps": steps,
    }
