#!/bin/bash
# check-clean-trees.sh — verify all git trees are clean.
# Checks repo root + all nested .git directories up to 3 levels deep.
set -euo pipefail
repo_root="$(git rev-parse --show-toplevel 2>/dev/null || echo "")"
if [ -z "$repo_root" ]; then echo "ERROR: not inside a git repository" >&2; exit 1; fi
dirty=0 output=""
main_status="$(git -C "$repo_root" status --short 2>/dev/null || true)"
if [ -n "$main_status" ]; then
  output+="DIRTY: $repo_root\n$(printf '%s\n' "$main_status" | sed 's/^/  /')\n"
  dirty=1
fi
while IFS= read -r gitdir; do
  nested_root="$(dirname "$gitdir")"
  [ "$nested_root" = "$repo_root" ] && continue
  nested_status="$(git -C "$nested_root" status --short 2>/dev/null || true)"
  if [ -n "$nested_status" ]; then
    output+="DIRTY: $nested_root\n$(printf '%s\n' "$nested_status" | sed 's/^/  /')\n"
    dirty=1
  fi
done < <(find "$repo_root" -maxdepth 3 -name ".git" -type d 2>/dev/null | head -20)
if [ "$dirty" -eq 1 ]; then
  echo -e "$output" | head -40
  echo "---"
  echo "Uncommitted changes detected. Commit session-attributed changes before"
  echo "session end; leave files you did not produce untouched and report them."
  exit 1
fi
exit 0
