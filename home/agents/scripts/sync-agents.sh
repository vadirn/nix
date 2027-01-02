#!/usr/bin/env bash
# Refresh all agent-related symlinks and rebuild CLAUDE.md.
# Runnable without darwin-rebuild.
#
# Mirrors the agent-related `home.file.*` entries in home/claude.nix,
# home/codex.nix and home/opencode.nix. Keep this list in sync with those files.
set -euo pipefail

ROOT="${ROOT:-$HOME/nix}"

# Format: "<path-under-$HOME>|<path-under-$ROOT>"
LINKS=(
  ".local/bin/skills-add|home/agents/scripts/skills-add.sh"
  ".local/bin/build-claude-md|home/claude/build-claude-md.sh"
  ".local/bin/sync-agents|home/agents/scripts/sync-agents.sh"
  ".local/bin/pr-template|home/agents/plugins/vdrn/skills/git/scripts/pr-template.sh"
  ".local/bin/pr-gif|home/agents/plugins/vdrn/skills/git/scripts/pr-gif.py"
  ".claude/settings.json|home/claude/settings.json"
  ".claude/hooks|home/claude/hooks"
  ".claude/bin|home/claude/bin"
  ".claude/agents|home/agents/agents"
  ".claude/output-styles|home/agents/output-styles"
  ".claude/statusline.sh|home/claude/statusline.sh"
  ".agents/skills/vdrn|home/agents/plugins/vdrn/skills"
  ".agents/skills/mac|home/agents/skills"
  ".config/opencode/opencode.json|home/opencode/opencode.json"
  ".config/opencode/AGENTS.md|home/agents/AGENTS.md"
  ".config/opencode/plugins/hooky|home/opencode/plugins/hooky"
  ".config/opencode/plugins/direnv|home/opencode/plugins/direnv"
)

for entry in "${LINKS[@]}"; do
  link="$HOME/${entry%%|*}"
  target="$ROOT/${entry##*|}"
  if [ ! -e "$target" ] && [ ! -L "$target" ]; then
    echo "warning: target missing, skipping: $target" >&2
    continue
  fi
  if [ -e "$link" ] && [ ! -L "$link" ]; then
    echo "error: refusing to replace real path: $link" >&2
    exit 1
  fi
  mkdir -p "$(dirname "$link")"
  ln -sfn "$target" "$link"
done

bash "$ROOT/home/claude/build-claude-md.sh"

# Earlier versions linked every skill by name. Those links would load each
# skill a second time, beside its plugin.
for dir in "$HOME/.claude/skills" "$HOME/.agents/skills"; do
  [ -d "$dir" ] || continue
  find "$dir" -maxdepth 1 -type l -lname "$ROOT/home/agents/skills/*" \
    -not -lname "$ROOT/home/agents/skills/*/?*" -delete
done

echo "synced agent symlinks and rebuilt CLAUDE.md"
