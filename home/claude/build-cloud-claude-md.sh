#!/usr/bin/env bash
# Write ~/.claude/CLAUDE.md for a Claude Code cloud session: AGENTS.md without
# the sections that need the Mac, then cloud-additions.md.
#
# A cloud environment's setup script runs it straight from GitHub:
#   curl -fsSL https://raw.githubusercontent.com/vadirn/nix/main/home/claude/build-cloud-claude-md.sh | bash
# Set REF to fetch another branch. Set ROOT to a checkout to build from local
# files instead, e.g. to preview:
#   ROOT=. OUT=/dev/stdout bash home/claude/build-cloud-claude-md.sh
set -euo pipefail

# AGENTS.md sections that depend on the vault, local skills, hooks or Mac-only
# CLIs. cloud-additions.md rewrites Tools, Commits and Web for the VM. Work
# state stays: crux is an account connector, which cloud sessions can reach.
DROP="Grounding|Filing|CLI tools|Commits|Web|Choosing a skill"

OUT="${OUT:-$HOME/.claude/CLAUDE.md}"
REF="${REF:-main}"
RAW="https://raw.githubusercontent.com/vadirn/nix/$REF"

read_file() {
  if [[ -n "${ROOT:-}" ]]; then
    cat "$ROOT/$1"
  else
    curl -fsSL "$RAW/$1"
  fi
}

agents="$(read_file home/agents/AGENTS.md)"
additions="$(read_file home/claude/cloud-additions.md)"

# Warn when a dropped heading no longer exists, so a renamed section is seen
# instead of passing into the cloud file unnoticed.
IFS='|' read -r -a dropped <<<"$DROP"
for heading in "${dropped[@]}"; do
  grep -qx "## $heading" <<<"$agents" || echo "build-cloud-claude-md: no '## $heading' section in AGENTS.md" >&2
done

mkdir -p "$(dirname "$OUT")"
{
  awk -v drop="^## (${DROP})\$" '
    /^```/ { fence = !fence }
    !fence && /^## / { skip = ($0 ~ drop) }
    !skip
  ' <<<"$agents"
  printf '\n%s\n' "$additions"
} >"$OUT"
echo "wrote $OUT" >&2
