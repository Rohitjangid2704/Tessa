import pytest

from tessa_api.schemas.enums import Tier0Check
from tessa_api.schemas.explore_actions import CLAIM_MAX_CHARS
from tessa_worker.lab.live.claims import (
    CLAIM_EMPTY,
    CLAIM_NEEDS_ASSERTION,
    CLAIM_TOO_LONG,
    ClaimError,
    claim_action,
)

TEXT_ASSERTION = {"check": "text_contains", "value": "Internal error"}


def test_no_claim_and_no_assertion_means_nothing_to_prove() -> None:
    assert claim_action(None, None) is None


def test_a_claim_with_a_typed_assertion_becomes_a_finish_action() -> None:
    action = claim_action("  The page shows a stack trace  ", TEXT_ASSERTION)
    assert action is not None
    assert action.kind == "finish"
    assert action.claim == "The page shows a stack trace"
    assert action.assertion is not None
    assert action.assertion.check is Tier0Check.text_contains
    assert action.assertion.value == "Internal error"


@pytest.mark.parametrize(
    ("claim", "assertion"), [("a claim", None), (None, TEXT_ASSERTION)], ids=["claim", "assertion"]
)
def test_a_claim_and_its_assertion_come_together(
    claim: str | None, assertion: dict[str, str] | None
) -> None:
    with pytest.raises(ClaimError, match=CLAIM_NEEDS_ASSERTION):
        claim_action(claim, assertion)


def test_a_blank_claim_is_refused() -> None:
    with pytest.raises(ClaimError, match=CLAIM_EMPTY):
        claim_action("   ", TEXT_ASSERTION)


def test_a_claim_over_the_limit_is_refused() -> None:
    with pytest.raises(ClaimError, match=CLAIM_TOO_LONG):
        claim_action("x" * (CLAIM_MAX_CHARS + 1), TEXT_ASSERTION)


@pytest.mark.parametrize(
    "assertion",
    [
        {"check": "latency", "value": "slow"},
        {"check": "text_contains", "value": ""},
        {"check": "text_contains"},
        {"value": "text only"},
        {"check": "nonsense", "value": "x"},
    ],
    ids=["not on a snapshot", "empty value", "no value", "no check", "unknown check"],
)
def test_an_assertion_code_cannot_decide_on_a_page_is_refused(assertion: dict[str, str]) -> None:
    with pytest.raises(ClaimError, match="the assertion is not valid"):
        claim_action("a claim", assertion)


def test_the_assertion_problem_names_the_field() -> None:
    with pytest.raises(ClaimError, match=r"\(value\)"):
        claim_action("a claim", {"check": "console"})
