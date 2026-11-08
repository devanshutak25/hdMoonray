#!/usr/bin/env bash
# Replay mnraker/windows commits onto the current branch of this submodule, one by one.
#   pick.sh           continue; stops at first conflict and lists conflicted files
#   pick.sh resolved  after fixing + 'git add': commit (or skip if now empty) and continue
set -u
gd=$(git rev-parse --git-dir); log="$gd/picked_commits"; touch "$log"
if [ "${1:-}" = resolved ]; then
  c=$(cat "$gd/CHERRY_PICK_HEAD"); git add -A
  if git diff --cached --quiet; then git cherry-pick --skip >/dev/null 2>&1 || git reset -q --merge; echo "skipped(empty) $c"
  else git -c core.editor=true cherry-pick --continue >/dev/null; echo "resolved $c"; fi
  echo "$c" >> "$log"
fi
base=$(git merge-base origin/main mnraker/windows)
for c in $(git rev-list --reverse --no-merges "$base"..mnraker/windows); do
  grep -q "^$c" "$log" && continue
  if ! git cherry-pick -x --allow-empty --keep-redundant-commits "$c" >/dev/null 2>&1; then
    echo "CONFLICT $(git log -1 --format='%h %s' "$c")"; git diff --name-only --diff-filter=U; exit 1
  fi
  echo "$c" >> "$log"; echo "ok $(git log -1 --format='%h %s' "$c")"
done
echo DONE
