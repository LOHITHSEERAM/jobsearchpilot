#!/bin/zsh -l
# JobSearchPilot, once a day: find and score new jobs, then submit the strong
# matches that pass every check (policy in applicant.yaml; dry runs if
# policy.submit is false). Everything else is parked with a notification.
cd "$(dirname "$0")/.." || exit 1
# uv lives in ~/.local/bin, which only ~/.zshrc puts on PATH, and launchd's login
# shell does not read ~/.zshrc: without this the 2026-11-28 run was "uv: not found".
export PATH="$HOME/.local/bin:$PATH"
echo "=== $(date '+%Y-%m-%d %H:%M') daily run"
uv run pilot run
uv run pilot apply --submit
echo "=== $(date '+%Y-%m-%d %H:%M') done"
