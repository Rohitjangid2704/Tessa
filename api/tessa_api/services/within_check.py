import json
from dataclasses import dataclass
from decimal import Context, Decimal, localcontext

from tessa_api.schemas.within import Within, finite_decimal

PRECISION = 200
SHOWN_LIMIT = 80


@dataclass(frozen=True, slots=True)
class WithinResult:
    holds: bool
    message: str
    expectation: str
    difference: Decimal | None = None
    limit: Decimal | None = None


def plain(number: Decimal) -> str:
    return format(number, "f")


def shown(value: object) -> str:
    if isinstance(value, Decimal):
        return plain(value)
    text = json.dumps(value, default=str)
    return text if len(text) <= SHOWN_LIMIT else text[:SHOWN_LIMIT] + "..."


def limit_text(spec: Within) -> str:
    parts: list[str] = []
    if spec.abs is not None:
        parts.append(f"abs {plain(Decimal(repr(spec.abs)))}")
    if spec.rel is not None:
        parts.append(f"rel {plain(Decimal(repr(spec.rel)))}")
    return " or ".join(parts)


def limit_of(target: Decimal, spec: Within) -> Decimal:
    limits = [Decimal(0)]
    if spec.abs is not None:
        limits.append(Decimal(repr(spec.abs)))
    if spec.rel is not None:
        limits.append(Decimal(repr(spec.rel)) * abs(target))
    return max(limits)


def within_holds(actual: object, target: object, spec: Within) -> WithinResult:
    wanted = finite_decimal(target)
    target_text = shown(target) if wanted is None else plain(wanted)
    expectation = f"within {limit_text(spec)} of {target_text}"
    if wanted is None:
        return WithinResult(False, f"the target {target_text} is not a number", expectation)
    number = finite_decimal(actual)
    with localcontext(Context(prec=PRECISION)):
        limit = limit_of(wanted, spec)
        difference = None if number is None else abs(number - wanted)
        holds = difference is not None and difference <= limit
    if difference is None:
        message = (
            f"{shown(actual)} is not a number; the target is {target_text} "
            f"and the limit is {plain(limit)}"
        )
    elif holds:
        message = (
            f"{shown(actual)} differs from the target {target_text} by {plain(difference)}, "
            f"within the limit {plain(limit)}"
        )
    else:
        message = (
            f"{shown(actual)} differs from the target {target_text} by {plain(difference)}, "
            f"above the limit {plain(limit)}"
        )
    return WithinResult(holds, message, expectation, difference, limit)
