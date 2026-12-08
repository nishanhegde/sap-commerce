#!/usr/bin/env bash
# Install the skills of this repo as plain Agent Skills (without the Claude Code plugin system).
#
#   ./install.sh --target claude|copilot|all | --dest DIR [--copy] [--force] [--remove]
#
#   --target claude    ~/.claude/skills/<skill>    (Claude Code personal skills)
#   --target copilot   ~/.copilot/skills/<skill>   (GitHub Copilot personal skills)
#   --target all       both
#   --dest DIR         install into DIR/<skill> instead, e.g. <repo>/.github/skills
#   --copy             copy the folder (default: symlink, so `git pull` updates it)
#   --force            replace an existing folder that is not our symlink
#   --remove           remove what this script installed
#
# Claude Code users normally install the plugin instead (see README); do not do both,
# or the skill is listed twice.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILLS=(sap-commerce-logs sap-commerce-hac sap-commerce-dynatrace)
LEGACY_SKILLS=(logs)   # pre-0.6 folder name; removed when it is ours
TARGET="" DEST="" COPY=0 FORCE=0 REMOVE=0

usage() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --target) TARGET="${2:-}"; shift 2 ;;
    --dest)   DEST="${2:-}"; shift 2 ;;
    --copy)   COPY=1; shift ;;
    --force)  FORCE=1; shift ;;
    --remove) REMOVE=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "Unknown option: $1" >&2; usage 1 ;;
  esac
done

dirs=()
if [ -n "$DEST" ]; then
  dirs+=("$DEST")
else
  case "$TARGET" in
    claude)  dirs+=("$HOME/.claude/skills") ;;
    copilot) dirs+=("$HOME/.copilot/skills") ;;
    all)     dirs+=("$HOME/.claude/skills" "$HOME/.copilot/skills") ;;
    "") echo "Pass --target or --dest." >&2; usage 1 ;;
    *) echo "Unknown target: $TARGET" >&2; usage 1 ;;
  esac
fi

for dir in "${dirs[@]}"; do
  for old in "${LEGACY_SKILLS[@]}"; do
    dst="$dir/$old"
    if { [ -L "$dst" ] && [ "$(readlink "$dst")" = "$REPO/skills/$old" ]; } ||
       [ -f "$dst/.installed-from-sap-commerce" ]; then
      rm -rf "$dst"; echo "removed  $dst (old name)"
    fi
  done
  for skill in "${SKILLS[@]}"; do
    src="$REPO/skills/$skill"
    dst="$dir/$skill"
    ours=0
    if [ -L "$dst" ] && [ "$(readlink "$dst")" = "$src" ]; then ours=1; fi
    if [ -f "$dst/SKILL.md" ] && [ -f "$dst/.installed-from-sap-commerce" ]; then ours=1; fi

    if [ "$REMOVE" = 1 ]; then
      if [ "$ours" = 1 ]; then rm -rf "$dst"; echo "removed  $dst"
      elif [ -e "$dst" ] || [ -L "$dst" ]; then echo "skipped  $dst (not installed by this script)"
      fi
      continue
    fi

    if [ -e "$dst" ] || [ -L "$dst" ]; then
      if [ "$ours" = 0 ] && [ "$FORCE" = 0 ]; then
        echo "exists   $dst (not ours; use --force to replace)" >&2
        exit 1
      fi
      rm -rf "$dst"
    fi
    mkdir -p "$dir"
    if [ "$COPY" = 1 ]; then
      cp -R "$src" "$dst"
      find "$dst" -name __pycache__ -type d -prune -exec rm -rf {} +
      touch "$dst/.installed-from-sap-commerce"
      echo "copied   $dst"
    else
      ln -s "$src" "$dst"
      echo "linked   $dst -> $src"
    fi
  done
done
