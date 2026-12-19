#!/usr/bin/env bash
# Stage, commit, and push results to main, rebasing on concurrent upstream commits.
# Usage: commit-and-push-results.sh <commit-message> <path>...
set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "usage: $0 <commit-message> <path>..." >&2
  exit 2
fi

COMMIT_MESSAGE="$1"
shift
MAX_ATTEMPTS="${MAX_ATTEMPTS:-5}"
RETRY_DELAY_SECONDS="${RETRY_DELAY_SECONDS:-2}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

git config user.name "github-actions[bot]"
git config user.email "github-actions[bot]@users.noreply.github.com"

git add "$@"
if git diff --staged --quiet; then
  echo "No changes to commit."
  exit 0
fi
git commit -m "$COMMIT_MESSAGE"

for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
  if git push origin HEAD:main; then
    echo "Pushed results to main (attempt ${attempt})"
    exit 0
  fi

  if [[ "$attempt" -eq "$MAX_ATTEMPTS" ]]; then
    break
  fi

  echo "Push rejected (attempt ${attempt}/${MAX_ATTEMPTS}); rebasing on origin/main and retrying"
  # Rebase prefers our replayed results on same-file conflicts (e.g. a rerun for the same date).
  if ! git pull --rebase --strategy-option=theirs origin main; then
    git rebase --abort >/dev/null 2>&1 || true
    echo "Failed to rebase onto origin/main (attempt ${attempt}/${MAX_ATTEMPTS})" >&2
    sleep "$RETRY_DELAY_SECONDS"
  fi
done

echo "Failed to push results after ${MAX_ATTEMPTS} attempts" >&2
exit 1
