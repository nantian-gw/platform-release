import json
import os
import shutil
from pathlib import Path
import subprocess

import pytest
import yaml

from tools import releasectl


def write_yaml(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def assert_check_evidence(
    check: dict,
    *,
    status: str,
    command: str,
    repo: str,
    scope: str,
) -> None:
    assert check == {
        "status": status,
        "command": command,
        "repo": repo,
        "scope": scope,
    }


def registry_payload() -> dict:
    return {
        "components": {
            "gateway": {
                "repo": "https://github.com/nantian-gw/gateway",
                "validate": [
                    {"id": "gateway-build", "run": "make build"},
                    {"id": "gateway-test", "run": "make test"},
                ],
            },
            "dataplane": {
                "repo": "https://github.com/nantian-gw/dataplane",
                "validate": [
                    {"id": "dataplane-build", "run": "cargo build --workspace"},
                ],
            },
        },
        "platformChecks": [
            {"id": "install-validation", "repo": "gateway", "run": "make e2e-smoke"},
            {"id": "gateway-api-conformance", "repo": "gateway", "run": "make conformance"},
        ],
    }


def manifest_payload(chart_repo: str = "https://chart.nantian.dev") -> dict:
    return {
        "platformVersion": "v2026.06.0-rc1",
        "baseRelease": None,
        "status": "candidate",
        "releaseDate": "2026-06-16",
        "components": {
            "gateway": {
                "repo": "https://github.com/nantian-gw/gateway",
                "tag": "v2026.06.0-rc1",
                "commit": "6a4b1fc102643ef4419eead8305c93e2922c74a4",
            },
            "dataplane": {
                "repo": "https://github.com/nantian-gw/dataplane",
                "tag": "v2026.06.0-rc1",
                "commit": "e70d52c12097d3d3b161c8b6e2084ff7413167ef",
            },
        },
        "artifacts": {
            "containerImages": {
                "gateway": "ghcr.io/nantian-gw/nantian-controlplane@sha256:" + "a" * 64,
                "dataplane": "ghcr.io/nantian-gw/dataplane@sha256:" + "b" * 64,
            },
            "helmChart": {
                "name": "nantian-gw",
                "version": "0.2.3",
                "repo": chart_repo,
            },
        },
    }


def manifest_schema() -> dict:
    return {
        "type": "object",
        "required": ["platformVersion", "status", "releaseDate", "components", "artifacts"],
        "properties": {
            "platformVersion": {"type": "string"},
            "status": {"type": "string"},
            "releaseDate": {"type": "string"},
            "components": {"type": "object"},
            "artifacts": {"type": "object"},
        },
    }


def summary_schema() -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["platformVersion", "status", "checks", "artifacts"],
        "properties": {
            "platformVersion": {"type": "string"},
            "status": {"type": "string"},
            "checks": {
                "type": "object",
                "additionalProperties": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["status"],
                    "properties": {
                        "status": {"type": "string"},
                        "command": {"type": "string"},
                        "repo": {"type": "string"},
                        "scope": {"type": "string"},
                    },
                },
            },
            "artifacts": {"type": "object"},
        },
    }


def write_release_inputs(
    tmp_path: Path,
    *,
    summary_payload: dict | None = None,
    chart_repo: str = "https://chart.nantian.dev",
) -> tuple[Path, Path, Path, Path, Path]:
    registry = tmp_path / "components/components.yaml"
    manifest = tmp_path / "releases/v2026.06.0-rc1/manifest.yaml"
    summary = tmp_path / "results/v2026.06.0-rc1/summary.yaml"
    manifest_schema_path = tmp_path / "schemas/manifest.schema.json"
    summary_schema_path = tmp_path / "schemas/summary.schema.json"

    write_yaml(registry, registry_payload())
    write_yaml(manifest, manifest_payload(chart_repo=chart_repo))
    write_yaml(
        summary,
        summary_payload
        or {
            "platformVersion": "v2026.06.0-rc1",
            "status": "pending",
            "checks": {},
            "artifacts": {},
        },
    )
    write_json(manifest_schema_path, manifest_schema())
    write_json(summary_schema_path, summary_schema())
    return registry, manifest, manifest_schema_path, summary, summary_schema_path


def test_validate_release_rejects_noncanonical_chart_repo(tmp_path: Path) -> None:
    registry, manifest, manifest_schema_path, summary, summary_schema_path = write_release_inputs(
        tmp_path,
        summary_payload={
            "platformVersion": "v2026.06.0-rc1",
            "status": "pending",
            "checks": {"gateway-build": {"status": "pending"}},
            "artifacts": {},
        },
        chart_repo="https://charts.nantian.dev",
    )

    with pytest.raises(ValueError, match="chart.nantian.dev"):
        releasectl.validate_release_files(
            registry,
            manifest,
            manifest_schema_path,
            summary,
            summary_schema_path,
        )


def test_initial_summary_contains_component_and_platform_checks(tmp_path: Path) -> None:
    summary = releasectl.build_initial_summary("v2026.06.0-rc1", registry_payload())
    assert summary["status"] == "pending"
    assert summary["checks"]["gateway-build"] == {
        "status": "pending",
        "command": "make build",
        "repo": "gateway",
        "scope": "component",
    }
    assert summary["checks"]["install-validation"] == {
        "status": "pending",
        "command": "make e2e-smoke",
        "repo": "gateway",
        "scope": "platform",
    }
    assert summary["checks"]["gateway-api-conformance"] == {
        "status": "pending",
        "command": "make conformance",
        "repo": "gateway",
        "scope": "platform",
    }


def test_validate_release_files_backfills_check_command_evidence(tmp_path: Path) -> None:
    registry, manifest, manifest_schema_path, summary, summary_schema_path = write_release_inputs(
        tmp_path,
        summary_payload={
            "platformVersion": "v2026.06.0-rc1",
            "status": "pending",
            "checks": {
                "gateway-build": {
                    "status": "passed",
                    "command": "stale command",
                    "repo": "stale",
                    "scope": "platform",
                }
            },
            "artifacts": {},
        },
    )

    _, _, rendered_summary = releasectl.validate_release_files(
        registry,
        manifest,
        manifest_schema_path,
        summary,
        summary_schema_path,
    )

    assert rendered_summary["checks"]["gateway-build"] == {
        "status": "passed",
        "command": "make build",
        "repo": "gateway",
        "scope": "component",
    }
    assert rendered_summary["checks"]["dataplane-build"] == {
        "status": "pending",
        "command": "cargo build --workspace",
        "repo": "dataplane",
        "scope": "component",
    }


def test_render_results_creates_human_readable_reports(tmp_path: Path) -> None:
    summary = {
        "platformVersion": "v2026.06.0-rc1",
        "status": "passed",
        "checks": {
            "gateway-build": {
                "status": "passed",
                "command": "make build",
                "repo": "gateway",
                "scope": "component",
            },
            "gateway-api-conformance": {
                "status": "passed",
                "command": "make conformance",
                "repo": "gateway",
                "scope": "platform",
            },
        },
        "artifacts": {
            "githubRun": "https://github.com/nantian-gw/platform-release/actions/runs/123456789",
        },
    }
    summary_path = tmp_path / "results/v2026.06.0-rc1/summary.yaml"
    write_yaml(summary_path, summary)
    matrix_path = tmp_path / "results/v2026.06.0-rc1/test-matrix.md"
    conformance_path = tmp_path / "results/v2026.06.0-rc1/conformance.md"
    artifacts_path = tmp_path / "results/v2026.06.0-rc1/artifacts.yaml"

    releasectl.render_results(summary_path, matrix_path, conformance_path, artifacts_path)

    matrix = matrix_path.read_text(encoding="utf-8")
    assert "| Check | Status | Scope | Repo | Command |" in matrix
    assert "| gateway-build | passed | component | gateway | `make build` |" in matrix
    assert "| gateway-api-conformance | passed | platform | gateway | `make conformance` |" in matrix
    assert "Gateway API conformance status: passed" in conformance_path.read_text(encoding="utf-8")
    artifact_index = yaml.safe_load(artifacts_path.read_text(encoding="utf-8"))
    assert artifact_index["githubRun"].endswith("/123456789")


def test_summary_schema_accepts_status_only_and_command_evidence_checks() -> None:
    schema = releasectl.load_schema(
        Path(__file__).resolve().parents[1] / "schemas/summary.schema.json"
    )

    releasectl.jsonschema.validate(
        {
            "platformVersion": "v2026.06.0-rc1",
            "status": "pending",
            "checks": {"gateway-build": {"status": "pending"}},
            "artifacts": {},
        },
        schema,
    )
    releasectl.jsonschema.validate(
        {
            "platformVersion": "v2026.06.0-rc1",
            "status": "passed",
            "checks": {
                "gateway-build": {
                    "status": "passed",
                    "command": "make build",
                    "repo": "gateway",
                    "scope": "component",
                }
            },
            "artifacts": {},
        },
        schema,
    )


def promotable_manifest_payload() -> dict:
    components = {
        name: {
            "repo": f"https://github.com/nantian-gw/{name}",
            "tag": "v2026.06.0-rc1",
            "commit": f"{index}" * 40,
        }
        for index, name in enumerate(
            ["gateway", "dataplane", "proto", "dashboard", "website", "helm-charts"],
            start=1,
        )
    }
    return {
        "platformVersion": "v2026.06.0-rc1",
        "baseRelease": None,
        "status": "candidate",
        "releaseDate": "2026-06-16",
        "components": components,
        "artifacts": {
            "containerImages": {
                "gateway": "ghcr.io/nantian-gw/nantian-controlplane@sha256:" + "a" * 64,
                "dataplane": "ghcr.io/nantian-gw/dataplane@sha256:" + "b" * 64,
            },
            "helmChart": {
                "name": "nantian-gw",
                "version": "0.2.3",
                "repo": "https://chart.nantian.dev",
            },
        },
    }


def promotable_summary_payload(status: str = "passed") -> dict:
    return {
        "platformVersion": "v2026.06.0-rc1",
        "status": status,
        "checks": {
            "gateway-build": {
                "status": status,
                "command": "make build",
                "repo": "gateway",
                "scope": "component",
            },
            "gateway-api-conformance": {
                "status": status,
                "command": "make conformance",
                "repo": "gateway",
                "scope": "platform",
            },
        },
        "artifacts": {
            "githubRun": "https://github.com/nantian-gw/platform-release/actions/runs/123456789",
        },
    }


def write_promotable_candidate(tmp_path: Path, *, summary_status: str = "passed") -> None:
    source_repo_root = Path(__file__).resolve().parents[1]
    shutil.copytree(source_repo_root / "schemas", tmp_path / "schemas")

    releases_root = tmp_path / "releases/v2026.06.0-rc1"
    results_root = tmp_path / "results/v2026.06.0-rc1"
    write_yaml(releases_root / "manifest.yaml", promotable_manifest_payload())
    (releases_root / "release-notes.md").write_text(
        "# v2026.06.0-rc1 Release Notes\n\nStatus: candidate\n",
        encoding="utf-8",
    )
    write_yaml(
        releases_root / "compatibility.yaml",
        {
            "platformVersion": "v2026.06.0-rc1",
            "compatibility": {
                "gateway": {
                    "dataplane": "v2026.06.0-rc1",
                    "proto": "v2026.06.0-rc1",
                },
                "helmChart": {"chartVersion": "0.2.3"},
            },
        },
    )
    write_yaml(results_root / "summary.yaml", promotable_summary_payload(summary_status))
    (results_root / "test-matrix.md").write_text(
        "# v2026.06.0-rc1 Test Matrix\n\nPending validation.\n",
        encoding="utf-8",
    )
    (results_root / "conformance.md").write_text(
        "# v2026.06.0-rc1 Conformance\n\nPending validation.\n",
        encoding="utf-8",
    )
    write_yaml(
        results_root / "artifacts.yaml",
        {"githubRun": "", "failure": ""},
    )


def test_promote_release_requires_passed_summary(tmp_path: Path) -> None:
    releases_root = tmp_path / "releases/v2026.06.0-rc1"
    results_root = tmp_path / "results/v2026.06.0-rc1"
    write_yaml(releases_root / "manifest.yaml", manifest_payload())
    (releases_root / "release-notes.md").write_text("# notes\n", encoding="utf-8")
    write_yaml(results_root / "summary.yaml", {"platformVersion": "v2026.06.0-rc1", "status": "failed", "checks": {}, "artifacts": {}})

    with pytest.raises(ValueError, match="status passed"):
        releasectl.promote_release(tmp_path, "v2026.06.0-rc1", "v2026.06.0")

    assert not (tmp_path / "releases/v2026.06.0").exists()
    assert not (tmp_path / "results/v2026.06.0").exists()


def test_promote_release_rewrites_all_final_artifacts(tmp_path: Path) -> None:
    write_promotable_candidate(tmp_path)

    releasectl.promote_release(tmp_path, "v2026.06.0-rc1", "v2026.06.0")

    final_release = tmp_path / "releases/v2026.06.0"
    final_results = tmp_path / "results/v2026.06.0"

    manifest = releasectl.load_yaml(final_release / "manifest.yaml")
    assert manifest["platformVersion"] == "v2026.06.0"
    assert manifest["status"] == "released"
    # Component tags are immutable and stay pinned to the promoted candidate tags.
    assert manifest["components"]["gateway"]["tag"] == "v2026.06.0-rc1"

    summary = releasectl.load_yaml(final_results / "summary.yaml")
    assert summary["platformVersion"] == "v2026.06.0"
    assert summary["status"] == "passed"

    notes = (final_release / "release-notes.md").read_text(encoding="utf-8")
    assert notes.splitlines()[0] == "# v2026.06.0 Release Notes"
    assert "Status: released" in notes
    assert "Status: candidate" not in notes
    assert "- gateway: `v2026.06.0-rc1`" in notes

    compatibility = releasectl.load_yaml(final_release / "compatibility.yaml")
    assert compatibility["platformVersion"] == "v2026.06.0"
    assert compatibility["compatibility"]["gateway"]["dataplane"] == "v2026.06.0-rc1"
    assert compatibility["compatibility"]["gateway"]["proto"] == "v2026.06.0-rc1"
    assert compatibility["compatibility"]["helmChart"]["chartVersion"] == "0.2.3"

    matrix = (final_results / "test-matrix.md").read_text(encoding="utf-8")
    assert matrix.splitlines()[0] == "# v2026.06.0 Test Matrix"
    assert "Overall status: `passed`" in matrix
    assert "| gateway-build | passed | component | gateway | `make build` |" in matrix
    assert "v2026.06.0-rc1" not in matrix

    conformance = (final_results / "conformance.md").read_text(encoding="utf-8")
    assert conformance.splitlines()[0] == "# v2026.06.0 Conformance"
    assert "Gateway API conformance status: passed" in conformance
    assert "v2026.06.0-rc1" not in conformance

    artifacts = releasectl.load_yaml(final_results / "artifacts.yaml")
    assert artifacts["githubRun"].endswith("/123456789")

    releasectl.validate_promoted_release(tmp_path, "v2026.06.0")


def test_promote_release_rejects_invalid_manifest_without_writing(tmp_path: Path) -> None:
    write_promotable_candidate(tmp_path)
    manifest_path = tmp_path / "releases/v2026.06.0-rc1/manifest.yaml"
    manifest = releasectl.load_yaml(manifest_path)
    manifest["platformVersion"] = "not-a-version"
    write_yaml(manifest_path, manifest)

    with pytest.raises(releasectl.jsonschema.ValidationError):
        releasectl.promote_release(tmp_path, "v2026.06.0-rc1", "v2026.06.0")

    assert not (tmp_path / "releases/v2026.06.0").exists()
    assert not (tmp_path / "results/v2026.06.0").exists()


def test_validate_promoted_release_rejects_stale_candidate_headers(tmp_path: Path) -> None:
    write_promotable_candidate(tmp_path)
    releasectl.promote_release(tmp_path, "v2026.06.0-rc1", "v2026.06.0")

    (tmp_path / "releases/v2026.06.0/release-notes.md").write_text(
        "# v2026.06.0-rc1 Release Notes\n\nStatus: candidate\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="release-notes.md"):
        releasectl.validate_promoted_release(tmp_path, "v2026.06.0")


def test_checked_in_v2026_06_0_metadata_is_consistent_and_not_released() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    release_dir = repo_root / "releases/v2026.06.0"
    results_dir = repo_root / "results/v2026.06.0"

    manifest = releasectl.load_yaml(release_dir / "manifest.yaml")
    summary = releasectl.load_yaml(results_dir / "summary.yaml")
    compatibility = releasectl.load_yaml(release_dir / "compatibility.yaml")

    assert manifest["platformVersion"] == "v2026.06.0"
    assert manifest["status"] == "retracted"
    assert summary["platformVersion"] == "v2026.06.0"
    assert summary["status"] == "failed"
    assert compatibility["platformVersion"] == "v2026.06.0"

    notes = (release_dir / "release-notes.md").read_text(encoding="utf-8")
    assert notes.splitlines()[0] == "# v2026.06.0 Release Notes"
    assert "Status: retracted" in notes
    assert "Status: candidate" not in notes
    assert (results_dir / "test-matrix.md").read_text(encoding="utf-8").splitlines()[0] == (
        "# v2026.06.0 Test Matrix"
    )
    assert (results_dir / "conformance.md").read_text(encoding="utf-8").splitlines()[0] == (
        "# v2026.06.0 Conformance"
    )
    with pytest.raises(ValueError):
        releasectl.validate_promoted_release(repo_root, "v2026.06.0")


def test_validate_promoted_release_rejects_non_passed_summary(tmp_path: Path) -> None:
    write_promotable_candidate(tmp_path)
    releasectl.promote_release(tmp_path, "v2026.06.0-rc1", "v2026.06.0")

    summary_path = tmp_path / "results/v2026.06.0/summary.yaml"
    summary = releasectl.load_yaml(summary_path)
    summary["status"] = "failed"
    write_yaml(summary_path, summary)

    with pytest.raises(ValueError, match="final summary status must be passed"):
        releasectl.validate_promoted_release(tmp_path, "v2026.06.0")


def test_run_validation_marks_active_failure_and_skips_later_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    registry, manifest, manifest_schema_path, summary, summary_schema_path = write_release_inputs(tmp_path)
    workspace = tmp_path / ".work/v2026.06.0-rc1"

    def fake_checkout_repo(repo: str, commit: str, target: Path) -> Path:
        target.mkdir(parents=True, exist_ok=True)
        return target

    def fake_run_command(command: str, cwd: Path) -> None:
        if command == "make test":
            raise subprocess.CalledProcessError(2, command)

    monkeypatch.setattr(releasectl, "checkout_repo", fake_checkout_repo)
    monkeypatch.setattr(releasectl, "run_command", fake_run_command)

    with pytest.raises(subprocess.CalledProcessError):
        releasectl.run_validation(
            registry,
            manifest,
            manifest_schema_path,
            summary,
            summary_schema_path,
            workspace,
        )

    rendered_summary = releasectl.load_yaml(summary)
    assert rendered_summary["status"] == "failed"
    assert_check_evidence(
        rendered_summary["checks"]["gateway-build"],
        status="passed",
        command="make build",
        repo="gateway",
        scope="component",
    )
    assert_check_evidence(
        rendered_summary["checks"]["gateway-test"],
        status="failed",
        command="make test",
        repo="gateway",
        scope="component",
    )
    assert_check_evidence(
        rendered_summary["checks"]["dataplane-build"],
        status="skipped-after-failure",
        command="cargo build --workspace",
        repo="dataplane",
        scope="component",
    )
    assert_check_evidence(
        rendered_summary["checks"]["install-validation"],
        status="skipped-after-failure",
        command="make e2e-smoke",
        repo="gateway",
        scope="platform",
    )
    assert_check_evidence(
        rendered_summary["checks"]["gateway-api-conformance"],
        status="skipped-after-failure",
        command="make conformance",
        repo="gateway",
        scope="platform",
    )
    assert rendered_summary["artifacts"]["failure"] == "command failed with exit code 2"


def test_run_validation_checkout_failure_does_not_claim_a_validation_check_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry, manifest, manifest_schema_path, summary, summary_schema_path = write_release_inputs(tmp_path)
    workspace = tmp_path / ".work/v2026.06.0-rc1"

    def fake_checkout_repo(repo: str, commit: str, target: Path) -> Path:
        raise subprocess.CalledProcessError(128, ["git", "clone", repo, str(target)])

    monkeypatch.setattr(releasectl, "checkout_repo", fake_checkout_repo)

    with pytest.raises(subprocess.CalledProcessError):
        releasectl.run_validation(
            registry,
            manifest,
            manifest_schema_path,
            summary,
            summary_schema_path,
            workspace,
        )

    rendered_summary = releasectl.load_yaml(summary)
    assert rendered_summary["status"] == "failed"
    assert_check_evidence(
        rendered_summary["checks"]["gateway-build"],
        status="skipped-after-failure",
        command="make build",
        repo="gateway",
        scope="component",
    )
    assert_check_evidence(
        rendered_summary["checks"]["gateway-test"],
        status="skipped-after-failure",
        command="make test",
        repo="gateway",
        scope="component",
    )
    assert_check_evidence(
        rendered_summary["checks"]["dataplane-build"],
        status="skipped-after-failure",
        command="cargo build --workspace",
        repo="dataplane",
        scope="component",
    )
    assert_check_evidence(
        rendered_summary["checks"]["install-validation"],
        status="skipped-after-failure",
        command="make e2e-smoke",
        repo="gateway",
        scope="platform",
    )
    assert_check_evidence(
        rendered_summary["checks"]["gateway-api-conformance"],
        status="skipped-after-failure",
        command="make conformance",
        repo="gateway",
        scope="platform",
    )
    assert rendered_summary["artifacts"]["failure"] == "command failed with exit code 128"


def test_run_validation_success_marks_component_and_platform_checks_passed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry, manifest, manifest_schema_path, summary, summary_schema_path = write_release_inputs(tmp_path)
    workspace = tmp_path / ".work/v2026.06.0-rc1"
    commands: list[tuple[str, Path, dict[str, str] | None]] = []
    prepared_aliases: list[tuple[str, str]] = []

    def fake_checkout_repo(repo: str, commit: str, target: Path) -> Path:
        target.mkdir(parents=True, exist_ok=True)
        return target

    def fake_run_command(command: str, cwd: Path, env: dict[str, str] | None = None) -> None:
        commands.append((command, cwd, env))

    def fake_prepare_release_image_alias(source: str, alias: str) -> None:
        prepared_aliases.append((source, alias))

    monkeypatch.setattr(releasectl, "checkout_repo", fake_checkout_repo)
    monkeypatch.setattr(releasectl, "run_command", fake_run_command)
    monkeypatch.setattr(releasectl, "prepare_release_image_alias", fake_prepare_release_image_alias)
    monkeypatch.setenv("GITHUB_RUN_ID", "123456789")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "nantian-gw/platform-release")

    releasectl.run_validation(
        registry,
        manifest,
        manifest_schema_path,
        summary,
        summary_schema_path,
        workspace,
    )

    rendered_summary = releasectl.load_yaml(summary)
    assert rendered_summary["status"] == "passed"
    assert_check_evidence(
        rendered_summary["checks"]["gateway-build"],
        status="passed",
        command="make build",
        repo="gateway",
        scope="component",
    )
    assert_check_evidence(
        rendered_summary["checks"]["gateway-test"],
        status="passed",
        command="make test",
        repo="gateway",
        scope="component",
    )
    assert_check_evidence(
        rendered_summary["checks"]["dataplane-build"],
        status="passed",
        command="cargo build --workspace",
        repo="dataplane",
        scope="component",
    )
    assert_check_evidence(
        rendered_summary["checks"]["install-validation"],
        status="passed",
        command="make e2e-smoke",
        repo="gateway",
        scope="platform",
    )
    assert_check_evidence(
        rendered_summary["checks"]["gateway-api-conformance"],
        status="passed",
        command="make conformance",
        repo="gateway",
        scope="platform",
    )
    assert rendered_summary["artifacts"]["githubRun"] == (
        "https://github.com/nantian-gw/platform-release/actions/runs/123456789"
    )
    assert prepared_aliases == [
        (
            "ghcr.io/nantian-gw/nantian-controlplane@sha256:" + "a" * 64,
            "nantian-gw-validation/controlplane:v2026.06.0-rc1",
        ),
        (
            "ghcr.io/nantian-gw/dataplane@sha256:" + "b" * 64,
            "nantian-gw-validation/dataplane:v2026.06.0-rc1",
        ),
    ]
    expected_image_env = {
        "CONTROL_PLANE_IMAGE": "nantian-gw-validation/controlplane:v2026.06.0-rc1",
        "DATA_PLANE_IMAGE": "nantian-gw-validation/dataplane:v2026.06.0-rc1",
    }
    assert commands == [
        ("make build", workspace / "gateway", None),
        ("make test", workspace / "gateway", None),
        ("cargo build --workspace", workspace / "dataplane", None),
        (
            "kustomize edit set image nantian-controlplane=nantian-gw-validation/controlplane:v2026.06.0-rc1",
            workspace / "gateway" / "deploy/kubernetes/overlays/kind-conformance",
            None,
        ),
        (
            "kustomize edit set image nantian-dataplane=nantian-gw-validation/dataplane:v2026.06.0-rc1",
            workspace / "gateway" / "deploy/kubernetes/overlays/kind-conformance",
            None,
        ),
        ("make e2e-smoke", workspace / "gateway", expected_image_env),
        ("make conformance", workspace / "gateway", expected_image_env),
    ]


def test_run_validation_clears_stale_failure_artifact_on_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry, manifest, manifest_schema_path, summary, summary_schema_path = write_release_inputs(
        tmp_path,
        summary_payload={
            "platformVersion": "v2026.06.0-rc1",
            "status": "failed",
            "checks": {
                "gateway-build": {"status": "passed"},
                "gateway-test": {"status": "failed"},
                "dataplane-build": {"status": "pending"},
                "install-validation": {"status": "pending"},
                "gateway-api-conformance": {"status": "pending"},
            },
            "artifacts": {"failure": "command failed with exit code 2"},
        },
    )
    workspace = tmp_path / ".work/v2026.06.0-rc1"

    def fake_checkout_repo(repo: str, commit: str, target: Path) -> Path:
        target.mkdir(parents=True, exist_ok=True)
        return target

    def fake_run_command(command: str, cwd: Path, env: dict[str, str] | None = None) -> None:
        return None

    def fake_prepare_release_image_alias(source: str, alias: str) -> None:
        return None

    monkeypatch.setattr(releasectl, "checkout_repo", fake_checkout_repo)
    monkeypatch.setattr(releasectl, "run_command", fake_run_command)
    monkeypatch.setattr(releasectl, "prepare_release_image_alias", fake_prepare_release_image_alias)

    releasectl.run_validation(
        registry,
        manifest,
        manifest_schema_path,
        summary,
        summary_schema_path,
        workspace,
    )

    rendered_summary = releasectl.load_yaml(summary)
    assert rendered_summary["status"] == "passed"
    assert rendered_summary["artifacts"].get("failure") is None


def test_run_validation_platform_checks_use_manifest_image_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry, manifest, manifest_schema_path, summary, summary_schema_path = write_release_inputs(tmp_path)
    workspace = tmp_path / ".work/v2026.06.0-rc1"
    calls: list[tuple[str, Path, dict[str, str] | None]] = []
    prepared_aliases: list[tuple[str, str]] = []

    def fake_checkout_repo(repo: str, commit: str, target: Path) -> Path:
        target.mkdir(parents=True, exist_ok=True)
        return target

    def fake_run_command(command: str, cwd: Path, env: dict[str, str] | None = None) -> None:
        calls.append((command, cwd, env))

    def fake_prepare_release_image_alias(source: str, alias: str) -> None:
        prepared_aliases.append((source, alias))

    monkeypatch.setattr(releasectl, "checkout_repo", fake_checkout_repo)
    monkeypatch.setattr(releasectl, "run_command", fake_run_command)
    monkeypatch.setattr(releasectl, "prepare_release_image_alias", fake_prepare_release_image_alias)

    releasectl.run_validation(
        registry,
        manifest,
        manifest_schema_path,
        summary,
        summary_schema_path,
        workspace,
    )

    assert prepared_aliases == [
        (
            "ghcr.io/nantian-gw/nantian-controlplane@sha256:" + "a" * 64,
            "nantian-gw-validation/controlplane:v2026.06.0-rc1",
        ),
        (
            "ghcr.io/nantian-gw/dataplane@sha256:" + "b" * 64,
            "nantian-gw-validation/dataplane:v2026.06.0-rc1",
        ),
    ]
    expected_image_env = {
        "CONTROL_PLANE_IMAGE": "nantian-gw-validation/controlplane:v2026.06.0-rc1",
        "DATA_PLANE_IMAGE": "nantian-gw-validation/dataplane:v2026.06.0-rc1",
    }
    assert calls == [
        ("make build", workspace / "gateway", None),
        ("make test", workspace / "gateway", None),
        ("cargo build --workspace", workspace / "dataplane", None),
        (
            "kustomize edit set image nantian-controlplane=nantian-gw-validation/controlplane:v2026.06.0-rc1",
            workspace / "gateway" / "deploy/kubernetes/overlays/kind-conformance",
            None,
        ),
        (
            "kustomize edit set image nantian-dataplane=nantian-gw-validation/dataplane:v2026.06.0-rc1",
            workspace / "gateway" / "deploy/kubernetes/overlays/kind-conformance",
            None,
        ),
        ("make e2e-smoke", workspace / "gateway", expected_image_env),
        ("make conformance", workspace / "gateway", expected_image_env),
    ]


def test_run_validation_prepares_gateway_smoke_overlay_from_manifest_images(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry, manifest, manifest_schema_path, summary, summary_schema_path = write_release_inputs(tmp_path)
    workspace = tmp_path / ".work/v2026.06.0-rc1"
    calls: list[tuple[str, Path, dict[str, str] | None]] = []

    def fake_checkout_repo(repo: str, commit: str, target: Path) -> Path:
        target.mkdir(parents=True, exist_ok=True)
        return target

    def fake_run_command(command: str, cwd: Path, env: dict[str, str] | None = None) -> None:
        calls.append((command, cwd, env))

    def fake_prepare_release_image_alias(source: str, alias: str) -> None:
        return None

    monkeypatch.setattr(releasectl, "checkout_repo", fake_checkout_repo)
    monkeypatch.setattr(releasectl, "run_command", fake_run_command)
    monkeypatch.setattr(releasectl, "prepare_release_image_alias", fake_prepare_release_image_alias)

    releasectl.run_validation(
        registry,
        manifest,
        manifest_schema_path,
        summary,
        summary_schema_path,
        workspace,
    )

    assert calls[3:5] == [
        (
            "kustomize edit set image nantian-controlplane=nantian-gw-validation/controlplane:v2026.06.0-rc1",
            workspace / "gateway" / "deploy/kubernetes/overlays/kind-conformance",
            None,
        ),
        (
            "kustomize edit set image nantian-dataplane=nantian-gw-validation/dataplane:v2026.06.0-rc1",
            workspace / "gateway" / "deploy/kubernetes/overlays/kind-conformance",
            None,
        ),
    ]


def test_checkout_repo_clears_existing_target_before_reclone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "workspace/gateway"
    dirty_file = target / "build/output.txt"
    dirty_file.parent.mkdir(parents=True, exist_ok=True)
    dirty_file.write_text("stale\n", encoding="utf-8")
    calls: list[tuple[list[str], Path | None]] = []

    def fake_run(cmd: list[str], check: bool, cwd: Path | None = None, **_: object) -> None:
        calls.append((cmd, cwd))
        if cmd[:3] == ["git", "clone", "--no-checkout"]:
            assert not target.exists()
            target.mkdir(parents=True, exist_ok=True)
        elif cmd[:2] == ["git", "fetch"]:
            assert cwd == target
            assert target.exists()
        elif cmd[:2] == ["git", "checkout"]:
            assert cwd == target
            assert target.exists()

    monkeypatch.setattr(releasectl.subprocess, "run", fake_run)

    result = releasectl.checkout_repo("https://github.com/nantian-gw/gateway", "deadbeef", target)

    assert result == target
    assert not dirty_file.exists()
    assert calls == [
        (
            ["git", "clone", "--no-checkout", "https://github.com/nantian-gw/gateway", str(target)],
            None,
        ),
        (["git", "fetch", "--depth", "1", "origin", "deadbeef"], target),
        (["git", "checkout", "--detach", "deadbeef"], target),
    ]


def test_collect_results_wrapper_works_from_another_cwd(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    summary = {
        "platformVersion": "v2026.06.0-rc1",
        "status": "passed",
        "checks": {
            "gateway-build": {"status": "passed"},
            "gateway-api-conformance": {"status": "passed"},
        },
        "artifacts": {},
    }
    summary_path = tmp_path / "results/v2026.06.0-rc1/summary.yaml"
    write_yaml(summary_path, summary)
    matrix_path = tmp_path / "results/v2026.06.0-rc1/test-matrix.md"
    conformance_path = tmp_path / "results/v2026.06.0-rc1/conformance.md"
    artifacts_path = tmp_path / "results/v2026.06.0-rc1/artifacts.yaml"
    other_cwd = tmp_path / "elsewhere"
    other_cwd.mkdir()
    env = os.environ.copy()
    env.pop("PYTHON_BIN", None)

    subprocess.run(
        [
            str(repo_root / "scripts/collect-results.sh"),
            str(summary_path),
            str(matrix_path),
            str(conformance_path),
            str(artifacts_path),
        ],
        cwd=other_cwd,
        check=True,
        env=env,
    )

    assert "| gateway-build | passed |" in matrix_path.read_text(encoding="utf-8")
    assert "Gateway API conformance status: passed" in conformance_path.read_text(encoding="utf-8")


def test_resolve_release_uses_controlplane_image_repo(tmp_path: Path) -> None:
    source_repo_root = Path(__file__).resolve().parents[1]
    repo_root = tmp_path / "repo"
    shutil.copytree(source_repo_root / "components", repo_root / "components")
    shutil.copytree(source_repo_root / "scripts", repo_root / "scripts")
    shutil.copytree(source_repo_root / "tools", repo_root / "tools")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_git = fake_bin / "git"
    fake_git.write_text(
        """#!/usr/bin/env bash
set -euo pipefail

if [[ "$1" == "ls-remote" && "$2" == "--tags" ]]; then
  case "$3" in
    https://github.com/nantian-gw/gateway) printf '%040d\trefs/tags/%s^{}\n' 1 "${4#refs/tags/}" ;;
    https://github.com/nantian-gw/dataplane) printf '%040d\trefs/tags/%s^{}\n' 2 "${4#refs/tags/}" ;;
    https://github.com/nantian-gw/proto) printf '%040d\trefs/tags/%s^{}\n' 3 "${4#refs/tags/}" ;;
    https://github.com/nantian-gw/dashboard) printf '%040d\trefs/tags/%s^{}\n' 4 "${4#refs/tags/}" ;;
    https://github.com/nantian-gw/website) printf '%040d\trefs/tags/%s^{}\n' 5 "${4#refs/tags/}" ;;
    https://github.com/nantian-gw/helm-charts) printf '%040d\trefs/tags/%s^{}\n' 6 "${4#refs/tags/}" ;;
    *) exit 1 ;;
  esac
  exit 0
fi

echo "unexpected git invocation: $*" >&2
exit 1
""",
        encoding="utf-8",
    )
    fake_git.chmod(0o755)

    generated_release = repo_root / "releases/v2026.06.0-rc1"
    generated_results = repo_root / "results/v2026.06.0-rc1"

    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    env["PYTHON_BIN"] = str(source_repo_root / ".venv/bin/python3")
    env["GATEWAY_TAG"] = "v2026.06.0-rc1"
    env["DATAPLANE_TAG"] = "v2026.06.0-rc1"
    env["PROTO_TAG"] = "v2026.06.0-rc1"
    env["DASHBOARD_TAG"] = "v2026.06.0-rc1"
    env["WEBSITE_TAG"] = "v2026.06.0-rc1"
    env["HELM_CHARTS_TAG"] = "v2026.06.0-rc1"
    env["GATEWAY_IMAGE_DIGEST"] = "sha256:" + "a" * 64
    env["DATAPLANE_IMAGE_DIGEST"] = "sha256:" + "b" * 64
    env["HELM_CHART_VERSION"] = "0.2.3"

    try:
        subprocess.run(
            [str(repo_root / "scripts/resolve-release.sh"), "v2026.06.0-rc1"],
            cwd=repo_root,
            env=env,
            check=True,
        )

        manifest = generated_release / "manifest.yaml"
        manifest_text = manifest.read_text(encoding="utf-8")
        assert "ghcr.io/nantian-gw/nantian-controlplane@sha256:" in manifest_text
        assert "ghcr.io/nantian-gw/gateway@sha256:" not in manifest_text
    finally:
        shutil.rmtree(generated_release, ignore_errors=True)
        shutil.rmtree(generated_results, ignore_errors=True)


def test_resolve_release_writes_release_date_as_string(tmp_path: Path) -> None:
    source_repo_root = Path(__file__).resolve().parents[1]
    repo_root = tmp_path / "repo"
    shutil.copytree(source_repo_root / "components", repo_root / "components")
    shutil.copytree(source_repo_root / "scripts", repo_root / "scripts")
    shutil.copytree(source_repo_root / "tools", repo_root / "tools")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_git = fake_bin / "git"
    fake_git.write_text(
        """#!/usr/bin/env bash
set -euo pipefail

if [[ "$1" == "ls-remote" && "$2" == "--tags" ]]; then
  case "$3" in
    https://github.com/nantian-gw/gateway) printf '%040d\trefs/tags/%s^{}\n' 1 "${4#refs/tags/}" ;;
    https://github.com/nantian-gw/dataplane) printf '%040d\trefs/tags/%s^{}\n' 2 "${4#refs/tags/}" ;;
    https://github.com/nantian-gw/proto) printf '%040d\trefs/tags/%s^{}\n' 3 "${4#refs/tags/}" ;;
    https://github.com/nantian-gw/dashboard) printf '%040d\trefs/tags/%s^{}\n' 4 "${4#refs/tags/}" ;;
    https://github.com/nantian-gw/website) printf '%040d\trefs/tags/%s^{}\n' 5 "${4#refs/tags/}" ;;
    https://github.com/nantian-gw/helm-charts) printf '%040d\trefs/tags/%s^{}\n' 6 "${4#refs/tags/}" ;;
    *) exit 1 ;;
  esac
  exit 0
fi

echo "unexpected git invocation: $*" >&2
exit 1
""",
        encoding="utf-8",
    )
    fake_git.chmod(0o755)

    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    env["PYTHON_BIN"] = str(source_repo_root / ".venv/bin/python3")
    env["GATEWAY_TAG"] = "v2026.06.0-rc1"
    env["DATAPLANE_TAG"] = "v2026.06.0-rc1"
    env["PROTO_TAG"] = "v2026.06.0-rc1"
    env["DASHBOARD_TAG"] = "v2026.06.0-rc1"
    env["WEBSITE_TAG"] = "v2026.06.0-rc1"
    env["HELM_CHARTS_TAG"] = "v2026.06.0-rc1"
    env["GATEWAY_IMAGE_DIGEST"] = "sha256:" + "a" * 64
    env["DATAPLANE_IMAGE_DIGEST"] = "sha256:" + "b" * 64
    env["HELM_CHART_VERSION"] = "0.2.3"

    subprocess.run(
        [str(repo_root / "scripts/resolve-release.sh"), "v2026.06.0-rc1"],
        cwd=repo_root,
        env=env,
        check=True,
    )

    manifest = releasectl.load_yaml(repo_root / "releases/v2026.06.0-rc1/manifest.yaml")
    assert isinstance(manifest["releaseDate"], str)


REPO_ROOT = Path(__file__).resolve().parents[1]


def load_repo_schema(name: str) -> dict:
    return releasectl.load_schema(REPO_ROOT / "schemas" / name)


def versioned_release_documents(version: str) -> tuple[dict, dict]:
    manifest = releasectl.load_yaml(REPO_ROOT / "releases/v2026.08.0-alpha.1/manifest.yaml")
    summary = releasectl.load_yaml(REPO_ROOT / "results/v2026.08.0-alpha.1/summary.yaml")
    manifest["platformVersion"] = version
    summary["platformVersion"] = version
    return manifest, summary


def test_repository_schemas_match_canonical_version_patterns() -> None:
    manifest_schema = load_repo_schema("manifest.schema.json")
    summary_schema = load_repo_schema("summary.schema.json")

    assert manifest_schema["properties"]["platformVersion"]["pattern"] == releasectl.PLATFORM_VERSION_PATTERN
    assert summary_schema["properties"]["platformVersion"]["pattern"] == releasectl.PLATFORM_VERSION_PATTERN
    assert manifest_schema["properties"]["baseRelease"]["pattern"] == releasectl.FINAL_VERSION_PATTERN


def test_committed_alpha_manifest_and_summary_validate() -> None:
    manifest = releasectl.load_yaml(REPO_ROOT / "releases/v2026.08.0-alpha.1/manifest.yaml")
    summary = releasectl.load_yaml(REPO_ROOT / "results/v2026.08.0-alpha.1/summary.yaml")

    releasectl.jsonschema.validate(manifest, load_repo_schema("manifest.schema.json"))
    releasectl.jsonschema.validate(summary, load_repo_schema("summary.schema.json"))


@pytest.mark.parametrize(
    "version",
    [
        "v2026.06.0",
        "v2026.06.0-rc1",
        "v2026.06.0-rc.1",
        "v2026.08.0-alpha.1",
        "v2026.08.0-beta.1",
        "v2026.08.0-beta1",
    ],
)
def test_repository_schemas_accept_valid_platform_versions(version: str) -> None:
    manifest, summary = versioned_release_documents(version)

    releasectl.jsonschema.validate(manifest, load_repo_schema("manifest.schema.json"))
    releasectl.jsonschema.validate(summary, load_repo_schema("summary.schema.json"))


@pytest.mark.parametrize(
    "version",
    [
        "v2026.06.0-alpha",
        "v2026.06.0-alpha.",
        "v2026.08.0-beta",
        "v2026.06.0-gamma1",
        "v2026.06.0-",
        "v2026.06.0-rc-1",
        "v2026.06.0-ALPHA.1",
        "v2026.6.0",
        "2026.06.0",
        "v2026.06",
        "v2026.06.0-rc1-extra",
        "",
    ],
)
def test_repository_schemas_reject_invalid_platform_versions(version: str) -> None:
    manifest, summary = versioned_release_documents(version)

    with pytest.raises(releasectl.jsonschema.ValidationError):
        releasectl.jsonschema.validate(manifest, load_repo_schema("manifest.schema.json"))
    with pytest.raises(releasectl.jsonschema.ValidationError):
        releasectl.jsonschema.validate(summary, load_repo_schema("summary.schema.json"))


def resolve_release_script_env(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    repo_root = tmp_path / "repo"
    shutil.copytree(REPO_ROOT / "scripts", repo_root / "scripts")
    shutil.copytree(REPO_ROOT / "tools", repo_root / "tools")
    env = os.environ.copy()
    for name in (
        "GATEWAY_TAG",
        "DATAPLANE_TAG",
        "PROTO_TAG",
        "DASHBOARD_TAG",
        "WEBSITE_TAG",
        "HELM_CHARTS_TAG",
        "GATEWAY_IMAGE_DIGEST",
        "DATAPLANE_IMAGE_DIGEST",
        "HELM_CHART_VERSION",
    ):
        env.pop(name, None)
    env["PYTHON_BIN"] = str(REPO_ROOT / ".venv/bin/python3")
    return repo_root, env


@pytest.mark.parametrize("version", ["v2026.06.0-rc1", "v2026.08.0-alpha.1", "v2026.08.0-beta.1"])
def test_resolve_release_accepts_supported_platform_versions(tmp_path: Path, version: str) -> None:
    repo_root, env = resolve_release_script_env(tmp_path)

    result = subprocess.run(
        [str(repo_root / "scripts/resolve-release.sh"), version],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "platform version must match" not in result.stderr
    assert "missing required environment variable: GATEWAY_TAG" in result.stderr


@pytest.mark.parametrize("version", ["v2026.06.0-alpha", "v2026.06.0-gamma1", "v2026.6.0"])
def test_resolve_release_rejects_invalid_platform_versions(tmp_path: Path, version: str) -> None:
    repo_root, env = resolve_release_script_env(tmp_path)

    result = subprocess.run(
        [str(repo_root / "scripts/resolve-release.sh"), version],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    assert "platform version must match" in result.stderr
