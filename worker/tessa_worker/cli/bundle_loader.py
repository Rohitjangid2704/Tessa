"""Read a bundle folder from disk and validate it with the code the platform's upload uses.

`load_bundle` builds the same `path -> bytes` map that `extract_archive` builds from a zip (same
path rules, same text normalisation, same ignored files) and then calls the pure functions of the
upload: `load_manifest`, `validate_bundle` and `validate_scenario_text`. Nothing is re-implemented,
so a bundle that loads here without errors passes the upload checks, and the other way round.

Content problems never raise: they come back as strings in `LocalBundle.errors` and `warnings`,
each starting with the file (and line) they belong to. Only a bundle that cannot be found, or whose
manifest cannot be read as a valid manifest at all, raises `BundleLoadError`.
"""

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from tessa_api.errors import ApiError
from tessa_api.schemas.bundle import BundleManifest
from tessa_api.schemas.bundles import BundleValidationError
from tessa_api.schemas.enums import OracleApproval
from tessa_api.schemas.scenario import ScenarioDoc
from tessa_api.schemas.scenarios import ScenarioIssue
from tessa_api.services.bundle_archive import (
    BUNDLE_ROOT_FOLDER,
    is_ignored_silently,
    normalise_entry_name,
    to_normalised_text,
)
from tessa_api.services.bundle_validator import validate_bundle
from tessa_api.services.manifest_loader import MANIFEST_FILE, load_manifest
from tessa_api.services.scenario_import import (
    MAX_ISSUES_PER_FILE,
    SCENARIO_FOLDER,
    authored_key_of,
    scenario_paths,
)
from tessa_api.services.scenario_truth_checks import OracleView
from tessa_api.services.scenario_validator import (
    MAX_SCENARIO_BYTES,
    ScenarioBundleView,
    build_scenario_view,
    validate_scenario_text,
)
from tessa_api.services.secret_scan import scan_files
from tessa_api.services.truth_import import oracle_materials

MAX_FILES = 2000
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
ENV_FILE_PREFIX = ".env"
HIDDEN_PREFIX = "."


class BundleLoadError(Exception):
    """The bundle cannot be loaded at all; `problems` holds the details when there are some."""

    def __init__(self, message: str, problems: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.problems = problems


@dataclass(frozen=True)
class LocalScenario:
    """One valid scenario file. `key` is the scenario `id`, or its file when it declares none."""

    key: str
    title: str
    feature_id: str | None
    family: str
    role: str
    interface_id: str
    file: str
    doc: ScenarioDoc


@dataclass(frozen=True)
class LocalBundle:
    """A bundle read from disk.

    `files` holds every text file of the bundle by its posix path below `root`, normalised like an
    uploaded archive, so that the seed and oracle code can read `seeds/` and `oracle/` from memory.
    """

    root: Path
    manifest: BundleManifest
    scenarios: tuple[LocalScenario, ...]
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    files: Mapping[str, bytes] = field(default_factory=dict, repr=False, compare=False)

    @property
    def valid(self) -> bool:
        return not self.errors


def describe_problem(
    file: str,
    code: str,
    message: str,
    pointer: str | None = None,
    line: int | None = None,
    column: int | None = None,
) -> str:
    where = file
    if line is not None:
        where += f":{line}" if column is None else f":{line}:{column}"
    elif pointer:
        where += f" at {pointer}"
    return f"{where}: {message} ({code})"


def describe_validation(problem: BundleValidationError) -> str:
    return describe_problem(
        problem.file, problem.code, problem.message, problem.pointer, problem.line, problem.column
    )


def locate_root(path: Path) -> Path:
    if not path.is_dir():
        raise BundleLoadError(f"{path} is not a folder")
    for candidate in (path, path / BUNDLE_ROOT_FOLDER):
        if (candidate / MANIFEST_FILE).is_file():
            return candidate
    raise BundleLoadError(
        f"no {MANIFEST_FILE} found in {path} or in {path / BUNDLE_ROOT_FOLDER}; point tessa at "
        f"the {BUNDLE_ROOT_FOLDER}/ folder of the bundle or at its parent"
    )


def read_bundle_files(root: Path) -> tuple[dict[str, bytes], list[str]]:
    files: dict[str, bytes] = {}
    warnings: list[str] = []
    seen: dict[str, str] = {}
    for directory, directory_names, file_names in os.walk(root):
        directory_names[:] = sorted(
            name for name in directory_names if not name.startswith(HIDDEN_PREFIX)
        )
        for file_name in sorted(file_names):
            if file_name.startswith(ENV_FILE_PREFIX):
                continue
            if len(files) >= MAX_FILES:
                warnings.append(
                    f"the bundle has more than {MAX_FILES} files; the rest were not read "
                    "(too_many_entries)"
                )
                return files, warnings
            absolute = Path(directory) / file_name
            relative = absolute.relative_to(root).as_posix()
            ignored = read_one_file(absolute, relative, files, seen)
            if ignored is not None:
                warnings.append(f"{relative}: ignored, {ignored} (file_ignored)")
    return files, warnings


def read_one_file(
    absolute: Path, relative: str, files: dict[str, bytes], seen: dict[str, str]
) -> str | None:
    if absolute.is_symlink():
        return "symbolic links are not read"
    try:
        name = normalise_entry_name(relative)
    except ApiError as error:
        return error.message
    if not name or is_ignored_silently(name):
        return None
    key = name.casefold()
    if key in seen:
        return f"it collides with {seen[key]} after normalisation"
    try:
        size = absolute.stat().st_size
        if size > MAX_FILE_BYTES:
            return f"it is larger than {MAX_FILE_BYTES} bytes"
        content = absolute.read_bytes()
    except OSError as error:
        return f"it cannot be read ({type(error).__name__})"
    text = to_normalised_text(content)
    if text is None:
        return "it is binary or not valid UTF-8, only text is read"
    seen[key] = name
    files[name] = text
    return None


def oracle_views_of(manifest: BundleManifest, files: Mapping[str, bytes]) -> list[OracleView]:
    return [
        OracleView(
            name=material.name,
            approval=OracleApproval.approved,
            params_schema=material.params_schema,
            gold_keys=frozenset(
                str(point["key"]) for point in material.gold_points if "key" in point
            ),
        )
        for material in oracle_materials(manifest, files)
    ]


def describe_issue(file: str, issue: ScenarioIssue) -> str:
    return describe_problem(
        file, issue.code, issue.message, issue.pointer, issue.line, issue.column
    )


def scenario_issue_lines(file: str, issues: Sequence[ScenarioIssue]) -> list[str]:
    lines = [describe_issue(file, issue) for issue in issues[:MAX_ISSUES_PER_FILE]]
    if len(issues) > MAX_ISSUES_PER_FILE:
        lines.append(f"{file}: {len(issues) - MAX_ISSUES_PER_FILE} more problem(s) not shown")
    return lines


def check_scenario_files(
    files: Mapping[str, bytes], view: ScenarioBundleView
) -> tuple[list[LocalScenario], list[str], list[str]]:
    scenarios: list[LocalScenario] = []
    errors: list[str] = []
    warnings: list[str] = []
    seen: dict[str, str] = {}
    for file in scenario_paths(files):
        check = validate_scenario_text(files[file].decode("utf-8-sig"), view, MAX_SCENARIO_BYTES)
        warnings.extend(describe_issue(file, issue) for issue in check.validation.warnings)
        document = check.document
        if not check.validation.valid or document is None:
            errors.append(
                f"{file}: the scenario is not valid and was not loaded (scenario_rejected)"
            )
            errors.extend(scenario_issue_lines(file, check.validation.errors))
            continue
        if document.synthetic:
            errors.append(
                f"{file}: synthetic scenarios are created by Tessa and cannot be loaded from a "
                "bundle (synthetic_not_allowed)"
            )
            continue
        key = authored_key_of(document, file)
        if key in seen:
            errors.append(
                f"{file}: the scenario id {key!r} is already used by {seen[key]} "
                "(duplicate_scenario_id)"
            )
            continue
        seen[key] = file
        if document.feature_id is not None and not file.startswith(
            f"{SCENARIO_FOLDER}{document.feature_id}/"
        ):
            warnings.append(
                f"{file}: scenario files belong at {SCENARIO_FOLDER}{document.feature_id}/"
                "<slug>.yaml (scenario_path_convention)"
            )
        scenarios.append(
            LocalScenario(
                key=key,
                title=document.title,
                feature_id=document.feature_id,
                family=document.family,
                role=document.role,
                interface_id=document.interface_id,
                file=file,
                doc=document,
            )
        )
    return scenarios, errors, warnings


def secret_warnings(files: Mapping[str, bytes]) -> list[str]:
    return [
        f"{hit.path}:{hit.line}: an apparent secret ({hit.pattern}) is written in the file; "
        "use a placeholder and keep the value in the env file (secret_in_bundle)"
        for hit in scan_files(files)
    ]


def load_bundle(path: Path) -> LocalBundle:
    """Load and validate the bundle in `path`, which is the `tessa/` folder or its parent.

    Raises `BundleLoadError` when the folder or its manifest.yaml is missing, when the manifest is
    too large, or when it is not a valid manifest (the exception then carries the problems).
    """
    root = locate_root(path)
    files, warnings = read_bundle_files(root)
    manifest_content = files.get(MANIFEST_FILE)
    if manifest_content is None:
        raise BundleLoadError(f"{MANIFEST_FILE} in {root} is not readable text")
    try:
        loaded = load_manifest(
            manifest_content.decode("utf-8", errors="replace"), MAX_MANIFEST_BYTES
        )
    except ApiError as error:
        raise BundleLoadError(error.message) from None
    analysis = validate_bundle(loaded, files, True, MAX_MANIFEST_BYTES)
    errors = [describe_validation(problem) for problem in analysis.errors]
    manifest = analysis.manifest
    if manifest is None:
        raise BundleLoadError(f"{MANIFEST_FILE} is not a valid manifest", tuple(errors))
    warnings.extend(describe_validation(problem) for problem in analysis.warnings)
    warnings.extend(secret_warnings(files))
    declared_names = {variable.name for variable in manifest.environment}
    if analysis.env_template is not None:
        declared_names |= analysis.env_template.names
    view = build_scenario_view(
        manifest.model_dump(mode="json", by_alias=True),
        declared_names,
        oracle_views_of(manifest, files),
    )
    scenarios, scenario_errors, scenario_warnings = check_scenario_files(files, view)
    return LocalBundle(
        root=root,
        manifest=manifest,
        scenarios=tuple(scenarios),
        errors=(*errors, *scenario_errors),
        warnings=(*warnings, *scenario_warnings),
        files=files,
    )
