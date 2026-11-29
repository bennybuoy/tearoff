#!/usr/bin/env bash
# Install tearoff into an AI agent's customization directory.
#   ./install.sh hermes     -> ~/.hermes/skills/tearoff              (Hermes Agent skill)
#   ./install.sh claude     -> ~/.claude/skills/tearoff              (Claude Code skill)
#   ./install.sh agy        -> ~/.gemini/config/plugins/tearoff      (Google Antigravity plugin: skill + MCP)
#   ./install.sh agy-skill  -> ~/.gemini/config/skills/tearoff       (Google Antigravity skill only)
# Re-run after pulling updates.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$ROOT/skills/tearoff"

copy_skill() {
  local dest="$1"
  mkdir -p "$dest"
  cp -r "$SRC"/SKILL.md "$SRC"/scripts "$SRC"/references "$SRC"/examples "$dest"/
  find "$dest" -name __pycache__ -type d -prune -exec rm -rf {} +
}

case "${1:-}" in
  hermes)
    DEST="${HERMES_HOME:-$HOME/.hermes}/skills/tearoff"
    copy_skill "$DEST"
    echo "installed tearoff skill to $DEST"
    echo "next: python3 $DEST/scripts/tearoff.py setup --printer <printer ip>   then   ... tearoff.py test"
    ;;
  claude)
    DEST="$HOME/.claude/skills/tearoff"
    copy_skill "$DEST"
    echo "installed tearoff skill to $DEST"
    echo "next: python3 $DEST/scripts/tearoff.py setup --printer <printer ip>   then   ... tearoff.py test"
    ;;
  agy-skill)
    DEST="${AGY_CONFIG_DIR:-$HOME/.gemini/config}/skills/tearoff"
    copy_skill "$DEST"
    echo "installed tearoff skill to $DEST"
    echo "next: python3 $DEST/scripts/tearoff.py setup --printer <printer ip>   then   ... tearoff.py test"
    ;;
  agy)
    DEST="${AGY_CONFIG_DIR:-$HOME/.gemini/config}/plugins/tearoff"
    copy_skill "$DEST/skills/tearoff"
    cp "$ROOT/plugin.json" "$DEST/plugin.json"
    cat > "$DEST/mcp_config.json" <<EOF
{
  "mcpServers": {
    "tearoff": {
      "command": "python3",
      "args": ["$DEST/skills/tearoff/scripts/mcp_server.py"]
    }
  }
}
EOF
    echo "installed tearoff Antigravity plugin (skill + MCP server) to $DEST"
    echo "next: python3 $DEST/skills/tearoff/scripts/tearoff.py setup --printer <printer ip>   then   ... tearoff.py test"
    ;;
  *)
    echo "usage: install.sh hermes|claude|agy|agy-skill"
    exit 1
    ;;
esac
