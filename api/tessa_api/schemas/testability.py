from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.config import JsonDict

MAX_TESTABILITY_ITEMS = 100
MAX_NAME_CHARS = 200
MAX_LOCATION_CHARS = 300
TESTABILITY_GROUP = "Testability"

TestabilityProblem = Literal["no_accessible_name", "brittle_selector", "no_stable_id"]
TestabilityWidget = Literal["text", "select"]


def testability_config(title: str, description: str) -> ConfigDict:
    return ConfigDict(
        extra="allow",
        title=title,
        json_schema_extra={"description": description},
        populate_by_name=True,
        serialize_by_alias=True,
        str_strip_whitespace=True,
    )


def testability_field(
    title: str,
    description: str,
    examples: list[Any],
    order: int,
    widget: TestabilityWidget = "text",  # noqa: PT028
    **options: Any,
) -> Any:
    ui_hints: JsonDict = {
        "label": title,
        "group": TESTABILITY_GROUP,
        "order": order,
        "widget": widget,
    }
    return Field(
        title=title,
        description=description,
        examples=examples,
        json_schema_extra={"x-ui": ui_hints},
        **options,
    )


class TestabilityItem(BaseModel):
    __test__ = False

    model_config = testability_config(
        "Testability item",
        "One interactive element of a key flow that a test cannot address reliably: it has no "
        "accessible name and no stable id, or only a brittle selector reaches it.",
    )

    flow: str = testability_field(
        "Flow",
        "Id of the flow, or of the feature, in which the element is used.",
        ["login_and_chat", "auth.login.staff"],
        1,
        min_length=1,
        max_length=MAX_NAME_CHARS,
    )
    element: str = testability_field(
        "Element",
        "What the element is, in words a person can find on the page.",
        ["clear chat button"],
        2,
        min_length=1,
        max_length=MAX_NAME_CHARS,
    )
    problem: TestabilityProblem = testability_field(
        "Problem",
        "Why a test cannot address the element: no_accessible_name (a screen reader announces "
        "nothing), brittle_selector (only a generated class or a position reaches it) or "
        "no_stable_id (its name is not unique or can change, and it has no test id).",
        ["no_accessible_name"],
        3,
        "select",
    )
    where: str | None = testability_field(
        "Where",
        "File path or component in the app code where the element is defined.",
        ["demo/tessa_demo/pages.py", "ChatToolbar"],
        4,
        default=None,
        max_length=MAX_LOCATION_CHARS,
    )
    suggestion: str | None = testability_field(
        "Suggestion",
        "What would make the element addressable: a role with a name, or a test id in the "
        "pattern component-element-role in kebab case.",
        ["button named Clear chat", "chat-clear-button"],
        5,
        default=None,
        max_length=MAX_LOCATION_CHARS,
    )
