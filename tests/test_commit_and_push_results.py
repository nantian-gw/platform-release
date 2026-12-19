import os
import shutil
import subprocess
from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts/commit-and-push-results.sh"


def load_nightly_workflow() -> dict:
    path = REPO_ROOT / ".github/workflows/nightly-conformance-perf.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def test_nightly_commit_steps_use_rebase_retry_helper() -> None:
    steps = load_nightly_workflow()["jobs"]["commit-results"]["steps"]
    expected_messages = {
        "Commit and push results (summary only, raw logs archived)": "record nightly conformance + performance",
        "Commit cleanup": "cleanup run.log files older than 30 days",
    }

    for step_name, message in expected_messages.items():
        step = next(step for step in steps if step.get("name") == step_name)
        assert "scripts/commit-and-push-results.sh" in step["run"]
        assert message in step["run"]
        assert "results/nightly/" in step["run"]

    script = SCRIPT.read_text(encoding="utf-8")
    assert "git pull --rebase" in script
    assert "origin main" in script
    assert "MAX_ATTEMPTS" in script


def test_commit_and_push_results_rebases_when_main_advances(tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(origin)], check=True, capture_output=True)

    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(origin), str(seed)], check=True, capture_output=True)
    run_git(seed, "config", "user.name", "Test User")
    run_git(seed, "config", "user.email", "test@example.com")
    results_dir = seed / "results/nightly/2026-12-19"
    results_dir.mkdir(parents=True)
    (results_dir / "summary.md").write_text("initial\n", encoding="utf-8")
    scripts_dir = seed / "scripts"
    scripts_dir.mkdir()
    shutil.copy2(SCRIPT, scripts_dir / SCRIPT.name)
    run_git(seed, "add", ".")
    run_git(seed, "commit", "-m", "initial commit")
    run_git(seed, "push", "-u", "origin", "main")

    work = tmp_path / "work"
    subprocess.run(["git", "clone", str(origin), str(work)], check=True, capture_output=True)
    concurrent = tmp_path / "concurrent"
    subprocess.run(["git", "clone", str(origin), str(concurrent)], check=True, capture_output=True)
    run_git(concurrent, "config", "user.name", "Test User")
    run_git(concurrent, "config", "user.email", "test@example.com")

    (work / "results/nightly/2026-12-19/summary.md").write_text("nightly run results\n", encoding="utf-8")
    (concurrent / "results/nightly/2026-12-19/summary.md").write_text("concurrent main commit\n", encoding="utf-8")
    run_git(concurrent, "add", "results/nightly/2026-12-19/summary.md")
    run_git(concurrent, "commit", "-m", "concurrent main commit")
    run_git(concurrent, "push", "origin", "main")

    env = {**os.environ, "MAX_ATTEMPTS": "3", "RETRY_DELAY_SECONDS": "0"}
    result = subprocess.run(
        ["bash", str(work / "scripts/commit-and-push-results.sh"), "chore(results): nightly run", "results/nightly/"],
        cwd=work,
        text=True,
        capture_output=True,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "No changes to commit." not in result.stdout

    verify = tmp_path / "verify"
    subprocess.run(["git", "clone", str(origin), str(verify)], check=True, capture_output=True)
    assert (verify / "results/nightly/2026-12-19/summary.md").read_text(encoding="utf-8") == "nightly run results\n"
    subjects = run_git(verify, "log", "--format=%s", "main").stdout.splitlines()
    assert subjects[0] == "chore(results): nightly run"
    assert subjects[1] == "concurrent main commit"
