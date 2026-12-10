#!/usr/bin/env bash
# Install article-finder into the user skill folder of Claude Code, Codex and/or OpenCode
# (Linux, macOS, or Git Bash on Windows). Copies files; never creates symlinks.
#
# User skill folders, as documented (checked 2026-12-03):
#   Claude Code  $HOME/.claude/skills           https://code.claude.com/docs/en/skills
#   Codex        $HOME/.agents/skills           https://learn.chatgpt.com/docs/build-skills
#                                               (formerly developers.openai.com/codex/skills)
#   OpenCode     $HOME/.config/opencode/skills  https://opencode.ai/docs/skills
#                OpenCode also reads $HOME/.claude/skills and $HOME/.agents/skills, so when
#                Claude Code or Codex is installed too, OpenCode uses that copy (no duplicate).
#
# Usage: ./install.sh [--agents claude,codex,opencode] [--home DIR] [--replace]
#   default --agents: every agent found on this machine
#
# Updating an earlier install moves the old copy to <agent folder>/article-finder-backups/
# (named in the output). A folder called article-finder that this installer did NOT create
# (another skill with the same name) is left alone unless you pass --replace; then it is
# moved to that backup folder too. Nothing is ever deleted: if a folder cannot be moved,
# the installer stops and changes nothing. Re-running is safe, also after an interrupted install.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOME_DIR="${HOME}"
AGENTS=""
REPLACE=0
NAME="article-finder"
MARKER=".article-finder-install"
STAGE_MARKER=".article-finder-staging"   # marks a staging folder as this installer's own
STATUS=0

while [ $# -gt 0 ]; do
  case "$1" in
    --agents) AGENTS="$2"; shift 2 ;;
    --home) HOME_DIR="$2"; shift 2 ;;
    --replace) REPLACE=1; shift ;;
    -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

native_path() {  # absolute path as the agents on this OS expect it
  if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s\n' "$1"; fi
}

device_of() {  # filesystem id, so a "move" is always a rename and never copy-then-delete
  stat -c %d "$1" 2>/dev/null || stat -f %d "$1"
}

if [ -z "$AGENTS" ]; then
  found=()
  { [ -d "$HOME_DIR/.claude" ] || command -v claude >/dev/null 2>&1; } && found+=(claude)
  { [ -d "$HOME_DIR/.codex" ] || [ -d "$HOME_DIR/.agents" ] || command -v codex >/dev/null 2>&1; } && found+=(codex)
  { [ -d "$HOME_DIR/.config/opencode" ] || command -v opencode >/dev/null 2>&1; } && found+=(opencode)
  if [ ${#found[@]} -eq 0 ]; then
    echo "No Claude Code, Codex or OpenCode found. Choose explicitly, e.g. --agents opencode" >&2
    exit 1
  fi
  AGENTS="$(IFS=,; echo "${found[*]}")"
fi

agent_list=()
for a in ${AGENTS//,/ }; do  # a typo must not end in "installed" with nothing installed
  case "$a" in claude|codex|opencode) agent_list+=("$a") ;; *)
    echo "unknown agent '$a'. Choose from: claude, codex, opencode" >&2; exit 2 ;;
  esac
done
if [ ${#agent_list[@]} -eq 0 ]; then
  echo "no agent named. Choose from: claude, codex, opencode" >&2; exit 2
fi
AGENTS="$(IFS=,; echo "${agent_list[*]}")"   # one clean comma list, whatever separators were typed

has() { case ",$AGENTS," in *",$1,"*) return 0 ;; *) return 1 ;; esac; }

install_into() {  # $1 = agent label, $2 = skills folder
  local label="$1" skills="$2"
  local target="$skills/$NAME"
  local parent; parent="$(dirname "$skills")"
  mkdir -p "$skills"
  # Leftovers of an interrupted run: only a folder that carries this installer's staging
  # marker AND is over an hour old. A folder that merely has the name, or one a concurrent
  # run is still filling, is left alone.
  local old
  for old in "$parent"/.article-finder-staging-*; do
    [ -d "$old" ] && [ -f "$old/$STAGE_MARKER" ] || continue
    [ -n "$(find "$old/$STAGE_MARKER" -maxdepth 0 -mmin +60 2>/dev/null)" ] || continue
    rm -rf "$old"
  done
  local stage="$parent/.article-finder-staging-$$-$RANDOM"
  mkdir "$stage"
  echo "Staging folder of an article-finder installer run; removed by a later run after an hour." > "$stage/$STAGE_MARKER"
  cp "$SRC/SKILL.md" "$SRC/README.md" "$SRC/LICENSE" "$SRC/CHANGELOG.md" "$stage/"
  cp -R "$SRC/scripts" "$SRC/references" "$stage/"
  echo "Installed by article-finder's installer. Re-running the installer replaces this folder." > "$stage/$MARKER"
  find "$stage" -name '__pycache__' -type d -prune -exec rm -rf {} +
  local abs; abs="$(native_path "$target")"
  SKILL_DIR_VALUE="$abs" awk '
    /^SKILL_DIR: / && !done { print "SKILL_DIR: " ENVIRON["SKILL_DIR_VALUE"]; done=1; next }
    { print }' "$SRC/SKILL.md" > "$stage/SKILL.md"
  if [ -e "$target" ]; then
    # Python's own cache (written when the skill runs) is not a change to the skill.
    if diff -r -q -x __pycache__ -x "$STAGE_MARKER" "$target" "$stage" >/dev/null 2>&1; then
      rm -rf "$stage"
      echo "$label: already up to date at $abs"
      return
    fi
    if [ ! -f "$target/$MARKER" ] && [ "$REPLACE" -ne 1 ]; then
      rm -rf "$stage"
      echo "$label: NOT INSTALLED. $(native_path "$target") is a different skill called $NAME, not one" >&2
      echo "  this installer made. Nothing was changed. To move it to a backup folder and install" >&2
      echo "  article-finder in its place, run the installer again with --replace." >&2
      STATUS=1
      return
    fi
    # A backup folder of its own: plain mkdir fails when the name is taken (a re-run in the
    # same second), so an earlier backup is never merged into and mv never nests inside one.
    local stamp; stamp="$parent/article-finder-backups/$label-$(date +%Y%m%d-%H%M%S)"
    local backup="$stamp" tries=0
    mkdir -p "$parent/article-finder-backups"
    until mkdir "$backup" 2>/dev/null; do
      tries=$((tries + 1))
      if [ "$tries" -gt 20 ]; then
        rm -rf "$stage"
        echo "$label: NOT INSTALLED. Could not create a backup folder in $(native_path "$parent/article-finder-backups")." >&2
        echo "  Nothing was deleted or changed." >&2
        STATUS=1
        return
      fi
      backup="$stamp-$$-$RANDOM"
    done
    if [ "$(device_of "$target")" != "$(device_of "$backup")" ] || ! mv "$target" "$backup/$NAME"; then
      rm -rf "$stage"
      echo "$label: NOT INSTALLED. Could not move $(native_path "$target") aside (a file in it may be in use)." >&2
      echo "  Nothing was deleted or changed. Close programs using it and run the installer again." >&2
      STATUS=1
      return
    fi
    echo "$label: the previous $NAME was moved to $(native_path "$backup/$NAME")"
  fi
  # Tests only: something takes the install folder's name just before the final move.
  if [ -n "${ARTICLE_FINDER_TEST_TAKE_TARGET:-}" ]; then
    mkdir -p "$target" && echo "made by a test" > "$target/taken-by-test.txt"
  fi
  # The old copy is in the backups (or there was none), so the name must be free now. If
  # something took it meanwhile, stop: 'mv' onto an existing folder would nest the copy
  # inside it. The staging marker stays until the move succeeded, so a staging folder left
  # by a failure here is still recognised (and removed) as this installer's own.
  local nested; nested="$target/$(basename "$stage")"
  if [ -e "$target" ] || [ -L "$target" ] || ! mv "$stage" "$target" || [ -e "$nested" ]; then
    # 'mv' nested the copy when the folder appeared between the check and the move:
    # take our copy back out, leaving that folder as it was.
    if [ -e "$nested" ] && [ -f "$nested/$STAGE_MARKER" ]; then mv "$nested" "$stage" || true; fi
    rm -rf "$stage" 2>/dev/null || true   # our own marked staging folder; a later run removes any rest
    echo "$label: NOT INSTALLED. $abs appeared while installing (another installer or program?)." >&2
    echo "  It was left as it is. Close what uses it and run the installer again." >&2
    STATUS=1
    return
  fi
  rm -f "$target/$STAGE_MARKER"
  echo "$label: installed to $abs"
}

if has claude; then install_into "claude-code" "$HOME_DIR/.claude/skills"; fi
if has codex; then install_into "codex" "$HOME_DIR/.agents/skills"; fi
if has opencode; then
  if has claude || has codex; then
    echo "opencode: uses the copy above (OpenCode also reads .claude/skills and .agents/skills)"
  else
    install_into "opencode" "$HOME_DIR/.config/opencode/skills"
  fi
fi
# uv supplies pypdf; without it identity checks degrade to 'unverified', so say so loudly.
# ARTICLE_FINDER_UV names the command to look for (tests use it to simulate a missing uv).
if ! command -v "${ARTICLE_FINDER_UV:-uv}" >/dev/null 2>&1; then
  echo
  echo "WARNING: uv was not found. Without uv (or pypdf), downloaded files cannot be checked"
  echo "and are reported as unverified. Install uv with:"
  echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
  echo "then open a new terminal (uv: https://docs.astral.sh/uv/)."
  echo
fi
if [ "$STATUS" -ne 0 ]; then exit "$STATUS"; fi
echo "Restart the agent, then ask it to find an article by DOI. The first run asks for your email."
