from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from tessa_api.schemas.explore_actions import CLAIM_MAX_CHARS, FinishAction, SnapshotAssertion

CLAIM_NEEDS_ASSERTION = "a claim and its typed assertion are sent together or not at all"
CLAIM_EMPTY = "the claim is empty"
CLAIM_TOO_LONG = f"the claim is at most {CLAIM_MAX_CHARS} characters"
ASSERTION_PROBLEM_CHARS = 200


class ClaimError(ValueError):
    pass


def assertion_of(raw: Mapping[str, Any]) -> SnapshotAssertion:
    try:
        return SnapshotAssertion.model_validate(dict(raw))
    except ValidationError as error:
        first = error.errors(include_url=False)[0]
        where = ".".join(str(part) for part in first["loc"])
        message = f"the assertion is not valid ({where}): {first['msg']}"
        raise ClaimError(message[:ASSERTION_PROBLEM_CHARS]) from None


def claim_action(claim: str | None, assertion: Mapping[str, Any] | None) -> FinishAction | None:
    if claim is None and assertion is None:
        return None
    if claim is None or assertion is None:
        raise ClaimError(CLAIM_NEEDS_ASSERTION)
    text = claim.strip()
    if not text:
        raise ClaimError(CLAIM_EMPTY)
    if len(text) > CLAIM_MAX_CHARS:
        raise ClaimError(CLAIM_TOO_LONG)
    return FinishAction(kind="finish", claim=text, assertion=assertion_of(assertion))
