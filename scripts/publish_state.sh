#!/usr/bin/env bash
# Publish the swarm's live files to the orphan "data" branch so the dashboard can read them.
#   usage: scripts/publish_state.sh <data-dir> <worktree-dir>
# The data branch holds ONE commit that is rewritten on every publish (no history growth). It is owned by this script:
# nothing else should be pushed there. Only files the dashboard or a resumed run needs are copied; the raw bus log never is.
set -euo pipefail
SRC="${1:?data dir}"; WT="${2:?worktree dir}"
FILES=(state.json trade_log.jsonl policy.json policy_history.jsonl checkpoint.pkl)
for f in "${FILES[@]}"; do
  if [ -f "$SRC/$f" ]; then cp -f "$SRC/$f" "$WT/$f"; fi
done
cd "$WT"
git add -A
if git diff --cached --quiet; then echo "publish: nothing changed"; exit 0; fi
if git rev-parse --verify -q HEAD >/dev/null; then
  git commit -q --amend --no-edit --date "$(date -u +%Y-%m-%dT%H:%M:%SZ)" -m "live paper state $(date -u +%Y-%m-%dT%H:%M:%SZ)"
else
  git commit -q -m "live paper state $(date -u +%Y-%m-%dT%H:%M:%SZ)"
fi
git -c push.negotiate=false push -q --force origin HEAD:data
echo "publish: pushed $(git rev-parse --short HEAD) at $(date -u +%H:%M:%SZ)"
