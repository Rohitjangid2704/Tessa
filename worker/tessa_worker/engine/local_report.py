"""What a local run (`tessa run`) found, in the shapes that the file writers and the exit code use.

These are plain data. `tessa_worker.cli.runner` builds them, `tessa_worker.engine.report_files`
writes them as JSON and JUnit, and `tessa_worker.cli.main` turns them into an exit code.
"""

from dataclasses import dataclass
from datetime import datetime

from tessa_api.schemas.common import Verdict
from tessa_api.schemas.temporal import AttemptResult


@dataclass(frozen=True, slots=True)
class ScenarioOutcome:
    scenario_key: str  # the `id` of the scenario file, for example "demo-dirty-filter"
    title: str
    feature_id: str
    family: str
    role: str
    interface_id: str
    file: str  # path of the scenario file, relative to the bundle folder
    attempts: tuple[AttemptResult, ...]
    verdict: Verdict  # composed over the attempts the way a platform run composes them
    steps_dir: str | None  # folder with the step files of this scenario, relative to the output


@dataclass(frozen=True, slots=True)
class LocalRun:
    bundle_dir: str
    base_url: str | None
    k: int
    started_at: datetime
    finished_at: datetime
    scenarios: tuple[ScenarioOutcome, ...]
    notes: tuple[
        str, ...
    ] = ()  # warnings that are not scenario results, for example a skipped seed
