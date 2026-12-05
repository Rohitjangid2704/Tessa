from collections.abc import Mapping, Sequence
from typing import Any

from tessa_api.schemas.enums import CriterionKind, VerdictStatus
from tessa_worker.lab.simulate.outcomes import CheckOutcome

KINDS = frozenset(kind.value for kind in CriterionKind)


class CriterionInputError(ValueError):
    pass


def criterion_entry(item: Mapping[str, Any]) -> str:
    source = item.get("source")
    if isinstance(source, str) and source.strip():
        return source.strip()
    kind = item.get("kind")
    value = item.get("value")
    if not isinstance(kind, str) or kind.lower() not in KINDS:
        raise CriterionInputError("the criterion needs a kind: db, tool, text or judge")
    if not isinstance(value, str) or not value.strip():
        raise CriterionInputError("the criterion needs a value")
    return f"{kind.lower()}: {value.strip()}"


def kind_of_entry(entry: str) -> str:
    prefix, separator, _ = entry.partition(":")
    lowered = prefix.strip().lower()
    return lowered if separator and lowered in KINDS else CriterionKind.judge.value


def result_dict(index: int, source: str, kind: str, outcome: CheckOutcome) -> dict[str, Any]:
    return {
        "index": index,
        "criterion": source,
        "kind": kind,
        "status": outcome.status.value,
        "code": outcome.reason_code,
        "message": outcome.message,
    }


def problem_dict(index: int, source: str, code: str, message: str) -> dict[str, Any]:
    return {
        "index": index,
        "criterion": source,
        "kind": "unknown",
        "status": VerdictStatus.uncertain.value,
        "code": code,
        "message": message,
    }


def overall_passed(statuses: Sequence[str]) -> bool | None:
    if not statuses:
        return None
    if VerdictStatus.fail.value in statuses:
        return False
    if all(status == VerdictStatus.pass_.value for status in statuses):
        return True
    return None
