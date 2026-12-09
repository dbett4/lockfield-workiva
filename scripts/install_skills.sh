#!/usr/bin/env bash
# Skill installer for Lockfield for Workiva 1.3.0
# Targets: claude | codex | cursor | antigravity | all | <custom-dir>
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILLS_SRC="$(cd "$SCRIPT_DIR/../skills" && pwd)"
TARGET="${1:-all}"

install_into() {
  local dest="$1"
  mkdir -p "$dest"
  local count=0
  for skill_dir in "$SKILLS_SRC"/workiva-*; do
    [ -f "$skill_dir/SKILL.md" ] || continue
    local name
    name="$(basename "$skill_dir")"
    rm -rf "${dest:?}/$name"
    cp -R "$skill_dir" "$dest/$name"
    count=$((count + 1))
  done
  echo "Installed $count Lockfield Workiva skills into $dest"
}

case "$TARGET" in
  claude)      install_into "$HOME/.claude/skills" ;;
  codex)       install_into "$HOME/.codex/skills" ;;
  cursor)      install_into "$HOME/.cursor/skills" ;;
  antigravity) install_into "$HOME/.gemini/config/skills" ;;
  all)
    install_into "$HOME/.claude/skills"
    install_into "$HOME/.codex/skills"
    install_into "$HOME/.cursor/skills"
    install_into "$HOME/.gemini/config/skills"
    ;;
  *)
    install_into "$TARGET"
    ;;
esac
