#!/bin/bash
# Tests for env.sh, in both shells Claude can use
ENV_SH="$(cd "$(dirname "$0")" && pwd)/env.sh"
PASS=0
FAIL=0

TMPROOT=$(mktemp -d)
trap 'rm -rf "$TMPROOT"' EXIT

# direnv keeps its allow list under XDG_DATA_HOME. Scoping it to this run means
# no `direnv allow` below touches the real one.
export XDG_DATA_HOME="$TMPROOT/data"

check() { # desc, actual, expected
  if [ "$2" = "$3" ]; then
    PASS=$((PASS + 1))
  else
    FAIL=$((FAIL + 1))
    echo "FAIL: $1 (got '$2', want '$3')"
  fi
}

project() { # dir, .envrc text
  mkdir -p "$TMPROOT/$1"
  printf '%s\n' "$2" > "$TMPROOT/$1/.envrc"
  (cd "$TMPROOT/$1" && direnv allow) 2> /dev/null
}
# Runs a command as Claude does: a fresh shell in the project sources env.sh first.
in_shell() { # shell, project, command
  (cd "$TMPROOT/$2" && "$1" -c ". '$ENV_SH'; $3" 2> "$TMPROOT/err")
}
err() { cat "$TMPROOT/err"; }

mkdir -p "$TMPROOT/plain" "$TMPROOT/blocked"
echo 'export MARK=blocked' > "$TMPROOT/blocked/.envrc"
project loaded 'export MARK=hello; PATH_add "$PWD/bin"'
project override 'export PATH=/usr/bin:/bin'
project broken 'export MARK=partial; no_such_tool'
project failing 'exit 3'
project chatty 'echo progress note; echo "error (ignored): x"; echo "error: SQLite database x is busy"; export MARK=chatty'
project stdin 'cat > /dev/null; export MARK=stdin'
project edited 'export MARK=before'

for sh in bash zsh; do
  check "$sh: value reaches the shell" "$(in_shell $sh loaded 'echo "$MARK"')" "hello"
  check "$sh: working .envrc is silent" "$(err)" ""
  check "$sh: shim folder first, then the project's PATH" \
    "$(in_shell $sh loaded 'echo "$PATH"' | cut -d: -f1,2 | sed "s|:.*/loaded/|:loaded/|")" \
    "$HOME/.claude/bin:loaded/bin"
  check "$sh: shim folder survives a replaced PATH" \
    "$(in_shell $sh override 'echo "$PATH"')" "$HOME/.claude/bin:/usr/bin:/bin"
  check "$sh: no .envrc, no value" "$(in_shell $sh plain 'echo "${MARK-unset}"')" "unset"
  check "$sh: no .envrc is silent" "$(err)" ""

  # A parent that is itself a loaded shell: direnv must still export in full.
  check "$sh: loads under a loaded parent" \
    "$(in_shell $sh loaded "unset MARK; $sh -c '. \"$ENV_SH\"; echo \"\$MARK\"'")" "hello"

  check "$sh: blocked file exports nothing" \
    "$(in_shell $sh blocked 'echo "${MARK-unset}"')" "unset"
  check "$sh: blocked file says so" "$(err | grep -c 'is blocked')" "1"
  check "$sh: broken .envrc keeps what it exported" \
    "$(in_shell $sh broken 'echo "$MARK"')" "partial"
  check "$sh: broken .envrc names the error" \
    "$(err | grep -c 'no_such_tool: command not found')" "1"
  check "$sh: failing .envrc lets the command run" "$(in_shell $sh failing 'echo ran')" "ran"
  check "$sh: failing .envrc reports its status, without color" \
    "$(err)" "direnv: error exit status 3"
  check "$sh: other .envrc output is dropped" \
    "$(in_shell $sh chatty 'echo "$MARK"')$(err)" "chatty"
  check "$sh: the command keeps its stdin" \
    "$(echo input | in_shell $sh stdin 'cat; echo "$MARK"' | paste -sd ' ' -)" "input stdin"

  project edited "export MARK=after-$sh"
  check "$sh: the next command sees an edit" \
    "$(in_shell $sh edited 'echo "$MARK"')" "after-$sh"
done

echo "$((PASS + FAIL)) tests: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
