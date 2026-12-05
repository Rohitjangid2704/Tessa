from typing import Any

import pytest
import yaml

from tessa_api.schemas.bundle_files import Flow
from tessa_api.services.flow_lint import lint_flow_selectors
from tessa_api.services.scenario_validator import build_scenario_view, validate_scenario_text
from tessa_api.services.selector_lint import brittle_selector_message, brittle_selector_reason

BRITTLE = [
    (".css-1x2y3z", "generated class name 'css-1x2y3z'"),
    ("div.css-1x2y3z > button", "generated class name 'css-1x2y3z'"),
    (".card:not(.css-1x2y3z)", "generated class name 'css-1x2y3z'"),
    (".sc-bdnylx", "generated class name 'sc-bdnylx'"),
    ("._abc123", "generated class name '_abc123'"),
    (".btn-3f9a2c", "generated class name 'btn-3f9a2c'"),
    ("[class*='Button_root__3xK9a']", "generated class name 'Button_root__3xK9a'"),
    ("[class^=css-1x2y]", "generated class name 'css-1x2y'"),
    ("#btn-3f9a2c", "generated id 'btn-3f9a2c'"),
    ("#\\:r1\\:", "generated id"),
    ("id=css-1x2y3z", "generated id 'css-1x2y3z'"),
    ("li:nth-child(3) button", "position of the element (:nth-child)"),
    ("ul > li:nth-of-type(2)", "position of the element (:nth-of-type)"),
    ("li:first-child", "position of the element (:first-child)"),
    ("button >> nth=1", "position of the element (nth=1)"),
    ("text=Save >> nth=0", "position of the element (nth=0)"),
    ("xpath=//div[3]", "position of the element ([3])"),
    ("//div[@id='x']/div[2]/button", "position of the element ([2])"),
    ("/html/body/div/button", "absolute path"),
    ("xpath=//*[contains(@class, 'css-1x2y3z')]", "generated class name 'css-1x2y3z'"),
    ("xpath=//a/b/c/d/e", "chain of 5 steps"),
    ("a > b > c > d > e", "chain of 5 nested elements"),
    ("main > div > div > section > ul > button", "chain of 6 nested elements"),
]

STABLE = [
    "",
    "   ",
    "[data-testid=save]",
    "[data-testid=chat-input]",
    '[data-testid="css-1x2y3z"]',
    "[data-testid=a] >> visible=true",
    "data-testid=save",
    "#login",
    "#email",
    "#submit-1",
    "button[type=submit]",
    'role=button[name="Send"]',
    'internal:role=button[name="Send"i]',
    "text=Send",
    '"Send"',
    "text=li:nth-child(2)",
    "button:has-text('Send')",
    '[aria-label="Clear chat"]',
    '[title="a:nth-child(2)"]',
    ".btn-primary",
    ".col-md-12",
    ".html5-video",
    ".w-1\\/2",
    "form >> input",
    "a > b > c > d",
    "xpath=//button[@id='send']",
    "//form//button",
]


@pytest.mark.parametrize(("selector", "fragment"), BRITTLE)
def test_a_brittle_selector_gets_a_reason_that_names_what_is_brittle(
    selector: str, fragment: str
) -> None:
    reason = brittle_selector_reason(selector)
    assert reason is not None, selector
    assert fragment in reason


@pytest.mark.parametrize("selector", STABLE)
def test_a_stable_selector_gets_no_reason(selector: str) -> None:
    assert brittle_selector_reason(selector) is None


def test_the_message_names_the_selector_and_the_two_better_ways() -> None:
    reason = brittle_selector_reason(".btn-3f9a2c")
    assert reason is not None
    message = brittle_selector_message(".btn-3f9a2c", reason)
    assert "'.btn-3f9a2c'" in message
    assert "role and name" in message
    assert "data-testid" in message


def flow_with(*selectors: str) -> Flow:
    return Flow.model_validate(
        {
            "id": "chat",
            "title": "Chat",
            "feature_ids": ["chat.read.history"],
            "role": "anonymous",
            "steps": [{"action": "click", "target": {"selector": item}} for item in selectors],
        }
    )


def test_the_flow_linter_warns_for_each_brittle_selector_with_its_location() -> None:
    flow = flow_with("[data-testid=save]", ".btn-3f9a2c", "li:nth-child(2)")
    problems = lint_flow_selectors(flow)
    assert [(problem.code, problem.loc) for problem in problems] == [
        ("brittle_selector", ("steps", 1, "target", "selector")),
        ("brittle_selector", ("steps", 2, "target", "selector")),
    ]
    assert ".btn-3f9a2c" in problems[0].message


def test_the_flow_linter_is_silent_for_role_and_name_and_for_test_ids() -> None:
    flow = Flow.model_validate(
        {
            "id": "chat",
            "title": "Chat",
            "feature_ids": ["chat.read.history"],
            "role": "anonymous",
            "steps": [
                {"action": "click", "target": {"role": "button", "name": "Send"}},
                {"action": "click", "target": {"selector": "[data-testid=chat-clear-button]"}},
            ],
        }
    )
    assert lint_flow_selectors(flow) == []


def browser_scenario(target: dict[str, str], hidden: list[dict[str, str]]) -> str:
    document: dict[str, Any] = {
        "schema_version": 1,
        "title": "Staff clears the chat",
        "feature_id": "chat.read.history",
        "family": "chat",
        "role": "staff",
        "interface_id": "web_ui",
        "from_code": True,
        "steps": [
            {
                "adapter": "browser",
                "action": "click",
                "target": target,
                "expect": {"dom_state": {"hidden": hidden}},
            }
        ],
    }
    return yaml.safe_dump(document, sort_keys=False)


def test_the_scenario_validator_warns_for_brittle_selectors_of_browser_steps() -> None:
    manifest = {
        "roles": [{"id": "staff"}],
        "interfaces": [{"id": "web_ui", "kind": "browser"}],
        "features": [{"id": "chat.read.history", "interfaces": ["web_ui"], "roles": ["all"]}],
    }
    view = build_scenario_view(manifest, ())
    brittle = validate_scenario_text(
        browser_scenario({"selector": ".btn-3f9a2c"}, [{"selector": "li:nth-child(3)"}]), view
    )
    assert brittle.validation.valid is True
    assert [(issue.code, issue.pointer) for issue in brittle.validation.warnings] == [
        ("brittle_selector", "/steps/0/target/selector"),
        ("brittle_selector", "/steps/0/expect/dom_state/hidden/0/selector"),
    ]
    stable = validate_scenario_text(
        browser_scenario(
            {"role": "button", "name": "Clear chat"}, [{"selector": "[data-testid=chat-error]"}]
        ),
        view,
    )
    assert stable.validation.warnings == []
