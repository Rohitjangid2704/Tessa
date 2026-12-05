from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tessa_api.schemas.enums import FindingClass, Severity

SHADOW_PASSES_MIN: Final = 1
SHADOW_PASSES_MAX: Final = 20
DEFAULT_SHADOW_PASSES: Final = 3
SEVERITIES_LOW_TO_HIGH: Final[tuple[Severity, ...]] = (
    Severity.info,
    Severity.low,
    Severity.medium,
    Severity.high,
    Severity.critical,
)


def severity_at_least(severity: Severity, floor: Severity) -> bool:
    return SEVERITIES_LOW_TO_HIGH.index(severity) >= SEVERITIES_LOW_TO_HIGH.index(floor)


def duplicates_of(classes: list[FindingClass]) -> list[str]:
    seen: set[FindingClass] = set()
    repeated: set[str] = set()
    for item in classes:
        if item in seen:
            repeated.add(item.value)
        seen.add(item)
    return sorted(repeated)


class GatePolicy(BaseModel):
    """Which failing findings stop a release and which only advise.

    A failing finding blocks when its class is in `block_classes` and its severity is at least
    `block_min_severity`. Every other failing finding advises, including one whose class is in
    neither list.

    The default policy maps the decided wording to these classes: "wrong results" is
    `wrong_result`, "security boundaries" is `security_boundary`, "server errors" is
    `server_error` and "safety claims" is `safety_claim`. Every other class advises:
    `invariant_violation`, `contract`, `flaky`, `performance`, `accessibility` and `harness`.
    So a response that fails its schema check (`contract`), a leaked internal id or a write that
    is not idempotent (`invariant_violation`) and a flaky scenario only advise.

    An uncertain verdict is outside this policy: `block_uncertain` decides whether it stops the
    release. A schedule may be stricter than the default.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, title="GatePolicy")

    block_classes: list[FindingClass] = Field(
        description="finding classes that block when a failing finding is at least "
        "block_min_severity"
    )
    advise_classes: list[FindingClass] = Field(
        description="finding classes that are reported and never block; a class in neither list "
        "advises"
    )
    block_min_severity: Severity = Field(
        default=Severity.low,
        description="a failing finding below this severity advises even when its class blocks",
    )
    shadow_passes_required: int = Field(
        default=DEFAULT_SHADOW_PASSES,
        ge=SHADOW_PASSES_MIN,
        le=SHADOW_PASSES_MAX,
        description="passes in a row before a scenario, invariant or target in shadow counts",
    )
    block_uncertain: bool = Field(
        default=True,
        description="when true an uncertain verdict stops the release",
    )

    @model_validator(mode="after")
    def classes_do_not_overlap(self) -> Self:
        both = sorted(item.value for item in set(self.block_classes) & set(self.advise_classes))
        if both:
            raise ValueError(f"a class cannot both block and advise: {', '.join(both)}")
        for name in ("block_classes", "advise_classes"):
            repeated = duplicates_of(getattr(self, name))
            if repeated:
                raise ValueError(f"{name} lists a class twice: {', '.join(repeated)}")
        return self

    def blocks(self, finding_class: FindingClass, severity: Severity) -> bool:
        return finding_class in self.block_classes and severity_at_least(
            severity, self.block_min_severity
        )


DEFAULT_BLOCK_CLASSES: Final[tuple[FindingClass, ...]] = (
    FindingClass.wrong_result,
    FindingClass.security_boundary,
    FindingClass.server_error,
    FindingClass.safety_claim,
)

DEFAULT_GATE_POLICY: Final = GatePolicy(
    block_classes=list(DEFAULT_BLOCK_CLASSES),
    advise_classes=[item for item in FindingClass if item not in DEFAULT_BLOCK_CLASSES],
)
