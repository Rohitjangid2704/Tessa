from pathlib import Path

import pytest

from tessa_worker.cli.bundle_loader import BundleLoadError, load_bundle

MANIFEST = """\
schema: http://localhost:8000/schemas/bundle.v1.json
target_token: tgt_minimal234567abcdefghi
app:
  name: Notes API
  summary: A small notes service with a JSON API.
  kind: api
  how_to_run: uv run uvicorn notes.main:app --port 8080
interfaces:
  - id: notes_http
    kind: http
    base_path: /api
    health_endpoint: /health
roles:
  - id: anonymous
    level: 0
    description: Anyone, no login
features:
  - id: notes.read.list
    area: Notes
    kind: read
    description: List all notes
    interfaces: [notes_http]
    roles: [all]
    examples:
      - request:
          method: GET
          path: /api/notes
        expected: A JSON array of notes, newest first
environment:
  - name: NOTES_BASE_URL
    kind: url
    secret: false
    required: true
    purpose: Base URL of the QA deployment
    interfaces: [notes_http]
"""
ENV_TEMPLATE = "# Base URL of the QA deployment\nNOTES_BASE_URL=http://localhost:8080\n"
SCENARIO_PATH = "scenarios/notes.read.list/list-notes.yaml"


def scenario(scenario_id: str = "notes-list", role: str = "anonymous") -> str:
    return f"""\
schema_version: 1
id: {scenario_id}
title: List the notes
feature_id: notes.read.list
family: notes
role: {role}
interface_id: notes_http
steps:
  - adapter: http
    request:
      method: GET
      path: /api/notes
    expect:
      status: 200
"""


def write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_bundle(tmp_path: Path) -> Path:
    root = tmp_path / "tessa"
    write(root, "manifest.yaml", MANIFEST)
    write(root, "env.template", ENV_TEMPLATE)
    write(root, "README.md", "# Notes\n")
    write(root, SCENARIO_PATH, scenario())
    return root


def test_the_parent_folder_and_the_bundle_folder_load_the_same_bundle(tmp_path: Path) -> None:
    root = write_bundle(tmp_path)
    from_parent = load_bundle(tmp_path)
    from_root = load_bundle(root)
    assert from_parent.root == root
    assert from_root.root == root
    assert from_parent.manifest == from_root.manifest


def test_a_valid_bundle_yields_its_scenarios(tmp_path: Path) -> None:
    root = write_bundle(tmp_path)
    bundle = load_bundle(root)
    assert bundle.errors == ()
    assert bundle.valid
    assert [item.key for item in bundle.scenarios] == ["notes-list"]
    loaded = bundle.scenarios[0]
    assert loaded.file == SCENARIO_PATH
    assert loaded.title == "List the notes"
    assert loaded.feature_id == "notes.read.list"
    assert loaded.family == "notes"
    assert loaded.role == "anonymous"
    assert loaded.interface_id == "notes_http"
    assert loaded.doc.steps[0].adapter == "http"
    assert "manifest.yaml" in bundle.files


def test_an_invalid_scenario_is_reported_with_its_file_and_not_raised(tmp_path: Path) -> None:
    root = write_bundle(tmp_path)
    write(root, "scenarios/notes.read.list/broken.yaml", scenario("notes-broken", role="ghost"))
    bundle = load_bundle(root)
    report = "\n".join(bundle.errors)
    assert not bundle.valid
    assert "scenarios/notes.read.list/broken.yaml" in report
    assert "unknown_role" in report
    assert [item.key for item in bundle.scenarios] == ["notes-list"]


def test_a_repeated_scenario_id_is_reported(tmp_path: Path) -> None:
    root = write_bundle(tmp_path)
    write(root, "scenarios/notes.read.list/other.yaml", scenario())
    bundle = load_bundle(root)
    assert "duplicate_scenario_id" in "\n".join(bundle.errors)
    assert len(bundle.scenarios) == 1


def test_env_files_inside_the_bundle_folder_are_never_read(tmp_path: Path) -> None:
    root = write_bundle(tmp_path)
    write(root, ".env", "NOTES_TOKEN=do-not-read-me\n")
    bundle = load_bundle(root)
    assert ".env" not in bundle.files
    assert "do-not-read-me" not in "\n".join(bundle.warnings)


def test_a_missing_folder_raises(tmp_path: Path) -> None:
    with pytest.raises(BundleLoadError):
        load_bundle(tmp_path / "absent")


def test_a_folder_without_a_manifest_raises(tmp_path: Path) -> None:
    (tmp_path / "tessa").mkdir()
    with pytest.raises(BundleLoadError):
        load_bundle(tmp_path)


def test_a_manifest_that_is_not_valid_raises_with_its_problems(tmp_path: Path) -> None:
    root = write_bundle(tmp_path)
    write(root, "manifest.yaml", "app: [\n")
    with pytest.raises(BundleLoadError) as raised:
        load_bundle(root)
    assert raised.value.problems
    assert raised.value.problems[0].startswith("manifest.yaml")
