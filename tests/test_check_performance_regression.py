from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "check-performance-regression.sh"


def write_perf(path: Path, p99: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "scenarios": [{"p99": p99}],
        "success_rate": 1,
        "cpu": {"avg_m": 100},
        "memory": {"avg_mi": 100},
        "saturation": {"throughput_rps": 1000},
    }
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def run_script(
    results_dir: Path, github_output: Path, require_perf_data: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "RESULTS_DIR": str(results_dir),
        "GITHUB_OUTPUT": str(github_output),
    }
    env.pop("REQUIRE_PERF_DATA", None)
    if require_perf_data is not None:
        env["REQUIRE_PERF_DATA"] = require_perf_data
    return subprocess.run(
        ["bash", str(SCRIPT)],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def test_regression_exits_non_zero_and_marks_output(tmp_path: Path) -> None:
    today = datetime.now(timezone.utc).date()
    yesterday = today - timedelta(days=1)
    write_perf(tmp_path / yesterday.isoformat() / "performance.json", 100)
    write_perf(tmp_path / today.isoformat() / "performance.json", 250)
    output = tmp_path / "github-output"

    result = run_script(tmp_path, output, require_perf_data="1")

    assert result.returncode != 0
    assert "PERFORMANCE REGRESSION DETECTED" in result.stdout
    assert "regression=true" in output.read_text(encoding="utf-8")


def test_within_threshold_exits_zero(tmp_path: Path) -> None:
    today = datetime.now(timezone.utc).date()
    yesterday = today - timedelta(days=1)
    write_perf(tmp_path / yesterday.isoformat() / "performance.json", 100)
    write_perf(tmp_path / today.isoformat() / "performance.json", 105)
    output = tmp_path / "github-output"

    result = run_script(tmp_path, output, require_perf_data="1")

    assert result.returncode == 0
    assert "within baseline" in result.stdout
    assert not output.exists() or "regression=true" not in output.read_text(encoding="utf-8")


def test_missing_today_data_fails_when_performance_succeeded(tmp_path: Path) -> None:
    today = datetime.now(timezone.utc).date()
    yesterday = today - timedelta(days=1)
    write_perf(tmp_path / yesterday.isoformat() / "performance.json", 100)
    output = tmp_path / "github-output"

    result = run_script(tmp_path, output, require_perf_data="1")

    assert result.returncode != 0
    assert "No performance data for today" in result.stdout
    assert "regression=true" in output.read_text(encoding="utf-8")


def test_missing_today_data_skips_when_require_flag_unset(tmp_path: Path) -> None:
    output = tmp_path / "github-output"

    result = run_script(tmp_path, output)

    assert result.returncode == 0
    assert "skipping regression check" in result.stdout
    assert not output.exists()


def test_no_baseline_skips_regression_check(tmp_path: Path) -> None:
    today = datetime.now(timezone.utc).date()
    write_perf(tmp_path / today.isoformat() / "performance.json", 100)
    output = tmp_path / "github-output"

    result = run_script(tmp_path, output, require_perf_data="1")

    assert result.returncode == 0
    assert "No baseline data available" in result.stdout


def test_empty_today_data_fails_when_performance_succeeded(tmp_path: Path) -> None:
    today = datetime.now(timezone.utc).date()
    yesterday = today - timedelta(days=1)
    write_perf(tmp_path / yesterday.isoformat() / "performance.json", 100)
    today_file = tmp_path / today.isoformat() / "performance.json"
    today_file.parent.mkdir(parents=True, exist_ok=True)
    today_file.write_text("{}\n", encoding="utf-8")
    output = tmp_path / "github-output"

    result = run_script(tmp_path, output, require_perf_data="1")

    assert result.returncode != 0
    assert "has no usable metrics" in result.stdout
    assert "regression=true" in output.read_text(encoding="utf-8")


def test_invalid_today_json_fails_when_performance_succeeded(tmp_path: Path) -> None:
    today = datetime.now(timezone.utc).date()
    yesterday = today - timedelta(days=1)
    write_perf(tmp_path / yesterday.isoformat() / "performance.json", 100)
    today_file = tmp_path / today.isoformat() / "performance.json"
    today_file.parent.mkdir(parents=True, exist_ok=True)
    today_file.write_text("not json\n", encoding="utf-8")
    output = tmp_path / "github-output"

    result = run_script(tmp_path, output, require_perf_data="1")

    assert result.returncode != 0
    assert "is not valid JSON" in result.stdout
    assert "regression=true" in output.read_text(encoding="utf-8")


def test_partial_today_data_passes_when_metric_present(tmp_path: Path) -> None:
    today = datetime.now(timezone.utc).date()
    yesterday = today - timedelta(days=1)
    write_perf(tmp_path / yesterday.isoformat() / "performance.json", 100)
    today_file = tmp_path / today.isoformat() / "performance.json"
    today_file.parent.mkdir(parents=True, exist_ok=True)
    today_file.write_text('{"success_rate": 1}\n', encoding="utf-8")
    output = tmp_path / "github-output"

    result = run_script(tmp_path, output, require_perf_data="1")

    assert result.returncode == 0
    assert "within baseline" in result.stdout
    assert not output.exists() or "regression=true" not in output.read_text(encoding="utf-8")
