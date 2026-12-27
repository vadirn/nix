#!/bin/bash
# Tests for direnv-env.sh and direnv-live.sh, the file it has every command source
HOOK="$(cd "$(dirname "$0")" && pwd)/direnv-env.sh"
PASS=0
FAIL=0

TMPROOT=$(mktemp -d)
trap 'rm -rf "$TMPROOT"' EXIT

# direnv keeps its allow list under XDG_DATA_HOME. Scoping it to this run means
# the `direnv allow` below never touches the real one.
export XDG_DATA_HOME="$TMPROOT/data"
# With the guard set, /etc/zshenv leaves PATH and NIX_PATH as each case sets them.
export __NIX_DARWIN_SET_ENVIRONMENT_DONE=1

check() { # desc, actual, expected
  if [ "$2" = "$3" ]; then
    PASS=$((PASS + 1))
  else
    FAIL=$((FAIL + 1))
    echo "FAIL: $1 (got '$2', want '$3')"
  fi
}

check_match() { # desc, actual, pattern
  case "$2" in
    *$3*) check "$1" match match ;;
    *) check "$1" "$2" "*$3*" ;;
  esac
}

# Seeds an env file with one foreign line, then runs the hook against <cwd>.
# Sets ENVFILE and RC, and writes stderr to $TMPROOT/err.
run_hook() { # label, cwd, [env prefix words...]
  ENVFILE="$TMPROOT/env-$1.sh"
  local cwd="$2"
  shift 2
  echo 'export PATH="/sentinel/bin:$PATH"' > "$ENVFILE"
  printf '{"cwd":"%s"}' "$cwd" |
    CLAUDE_ENV_FILE="$ENVFILE" "$@" /bin/zsh "$HOOK" 2> "$TMPROOT/err"
  RC=$?
}

# Runs a command as Claude does: a fresh shell in <cwd> sources ENVFILE first.
in_shell() { # shell, cwd, command
  (cd "$2" && "$1" -c ". '$ENVFILE'; $3" 2> "$TMPROOT/live-err")
}

lines() { wc -l < "$1" | tr -d ' '; }
allowed() { (cd "$1" && direnv status --json | jq -r .state.foundRC.allowed); }
project() { # dir, .envrc text
  mkdir -p "$1"
  printf '%s\n' "$2" > "$1/.envrc"
  (cd "$1" && direnv allow) 2> /dev/null
}

# --- fixtures ---------------------------------------------------------------

mkdir -p "$TMPROOT/plain" "$TMPROOT/blocked" "$TMPROOT/fake"
echo 'export MARK=blocked' > "$TMPROOT/blocked/.envrc"
project "$TMPROOT/loaded" 'export MARK=hello; PATH_add "$PWD/bin"'
project "$TMPROOT/override" 'export PATH=/usr/bin:/bin'
project "$TMPROOT/broken" 'export MARK=partial; no_such_tool'
project "$TMPROOT/failing" 'exit 3'
project "$TMPROOT/chatty" 'echo progress note; echo "error (ignored): busy"; export MARK=chatty'
project "$TMPROOT/stdin" 'cat > /dev/null; export MARK=stdin'
project "$TMPROOT/nixpath" 'export SEEN="${NIX_PATH-unset}"'

# --- guards: the hook must write nothing at all -----------------------------

printf '{}' | env -u CLAUDE_ENV_FILE /bin/zsh "$HOOK" > /dev/null 2>&1
check "no CLAUDE_ENV_FILE exits clean" "$?" "0"

run_hook nodirenv "$TMPROOT/plain" env PATH=/usr/bin:/bin
check "no direnv: exit 0" "$RC" "0"
check "no direnv: env file untouched" "$(lines "$ENVFILE")" "1"

# --- the env file -----------------------------------------------------------

run_hook file "$TMPROOT/loaded" env
check "exit 0" "$RC" "0"
check "allowed file: no warning" "$(cat "$TMPROOT/err")" ""
check "adds one line after the foreign one" "$(lines "$ENVFILE")" "2"
printf '{"cwd":"%s"}' "$TMPROOT/plain" |
  CLAUDE_ENV_FILE="$ENVFILE" /bin/zsh "$HOOK" 2> /dev/null
check "second run adds no line" "$(lines "$ENVFILE")" "2"
# Some Claude versions join the file's lines with `&&`.
got=$(cd "$TMPROOT/loaded" && bash -c "$(paste -sd '~' "$ENVFILE" | sed 's/~/ \&\& /g') && echo \$MARK" 2>&1)
check "lines joined with && still load" "$got" "hello"

run_hook blocked "$TMPROOT/blocked" env
check "blocked: exit 0" "$RC" "0"
check_match "blocked: hook warns" "$(cat "$TMPROOT/err")" "direnv allow"

# The .envrc counts the env file's lines as it loads: the hook must have added
# its own by then, or a build that hits the hook's timeout would lose it.
project "$TMPROOT/once" 'wc -l < "$CLAUDE_ENV_FILE" | tr -d " " >> loads'
run_hook once "$TMPROOT/once" env
check "the hook loads the project once, after adding its line" \
  "$(cat "$TMPROOT/once/loads")" "2"

# --- live loading, in both shells Claude can use ------------------------------

for sh in bash zsh; do
  run_hook "live-$sh" "$TMPROOT/loaded" env
  check "$sh: value reaches the shell" \
    "$(in_shell $sh "$TMPROOT/loaded" 'echo "$MARK"')" "hello"
  check "$sh: working .envrc is silent" "$(cat "$TMPROOT/live-err")" ""
  check "$sh: project PATH first, foreign entry kept" \
    "$(in_shell $sh "$TMPROOT/loaded" 'echo "$PATH"' | cut -d: -f1,2 | sed 's|.*/loaded/|loaded/|')" \
    "loaded/bin:/sentinel/bin"
  check "$sh: leaving the project drops the value" \
    "$(in_shell $sh "$TMPROOT/plain" 'echo "${MARK-unset}"')" "unset"
  check "$sh: blocked file exports nothing" \
    "$(in_shell $sh "$TMPROOT/blocked" 'echo "${MARK-unset}"')" "unset"
  check_match "$sh: blocked file says so" "$(cat "$TMPROOT/live-err")" "is blocked"
  check_match "$sh: replaced PATH keeps the foreign entry" \
    "$(in_shell $sh "$TMPROOT/override" 'echo "$PATH"')" "/usr/bin:/bin:/sentinel/bin:"

  check "$sh: broken .envrc keeps what it exported" \
    "$(in_shell $sh "$TMPROOT/broken" 'echo "$MARK"')" "partial"
  check_match "$sh: broken .envrc names the error" \
    "$(cat "$TMPROOT/live-err")" "no_such_tool: command not found"
  check "$sh: failing .envrc lets the command run" \
    "$(in_shell $sh "$TMPROOT/failing" 'echo ran')" "ran"
  check "$sh: failing .envrc reports its status, without color" \
    "$(cat "$TMPROOT/live-err")" "direnv: error exit status 3"
  check "$sh: other .envrc output is dropped" \
    "$(in_shell $sh "$TMPROOT/chatty" 'echo "$MARK"')$(cat "$TMPROOT/live-err")" "chatty"
  check "$sh: the command keeps its stdin" \
    "$(echo input | in_shell $sh "$TMPROOT/stdin" 'cat; echo "$MARK"' | paste -sd ' ' -)" \
    "input stdin"

  # A parent that is itself a loaded shell: direnv must still export in full.
  check "$sh: loads under a loaded parent" \
    "$(in_shell $sh "$TMPROOT/loaded" "unset MARK __direnv_live_path; $sh -c '. \"$ENVFILE\"; echo \"\$MARK\"'")" \
    "hello"

  # SessionStart's and CwdChanged's env files both list the line.
  check "$sh: two env files load once" \
    "$(in_shell $sh "$TMPROOT/loaded" ". '$ENVFILE'; echo \"\$PATH\"" | tr ':' '\n' | grep -c '/loaded/bin$')" \
    "1"
done

# --- NIX_PATH missing while nix-darwin's guard is set ------------------------

# Like /etc/zshenv, the fake zsh yields NIX_PATH only while the guard is unset.
cat > "$TMPROOT/fake/zsh" << 'EOF'
#!/bin/bash
echo called >> "${0%/*}/calls"
[ -n "${__NIX_DARWIN_SET_ENVIRONMENT_DONE:-}" ] || echo 'nixpkgs=/fake'
EOF
chmod +x "$TMPROOT/fake/zsh"
run_hook nixpath "$TMPROOT/nixpath" env
seen() { # NIX_PATH assignment or -u NIX_PATH
  (cd "$TMPROOT/nixpath" && env "$@" PATH="$TMPROOT/fake:$PATH" \
    bash -c ". '$ENVFILE'; echo \"\$SEEN|\${NIX_PATH-unset}\"" 2>&1)
}
check "NIX_PATH set: passed on unchanged" "$(seen NIX_PATH=/parent)" "/parent|/parent"
check "NIX_PATH set: zsh never runs" "$(ls "$TMPROOT/fake")" "zsh"
check "NIX_PATH missing: direnv gets zsh's value" "$(seen -u NIX_PATH)" "nixpkgs=/fake|unset"
printf '#!/bin/bash\n' > "$TMPROOT/fake/zsh"
check "zsh yields nothing: NIX_PATH stays unset" "$(seen -u NIX_PATH)" "unset|unset"

# --- worktrees inherit the main checkout's trust ----------------------------

gitq() {
  GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 \
    git -c user.name=t -c user.email=t@t "$@" > /dev/null 2>&1
}
repo() { # dir, .envrc line
  mkdir -p "$1/sub"
  echo "$2" > "$1/.envrc"
  touch "$1/sub/.keep"
  gitq -C "$1" init -b main
  gitq -C "$1" add -A
  gitq -C "$1" commit -m init
}

repo "$TMPROOT/trusted" 'export MARK=trusted'
(cd "$TMPROOT/trusted" && direnv allow) 2> /dev/null
for wt in same sub changed denied; do
  gitq -C "$TMPROOT/trusted" worktree add "$TMPROOT/wt-$wt"
done
echo 'export MARK=changed' > "$TMPROOT/wt-changed/.envrc"
(cd "$TMPROOT/wt-denied" && direnv deny) 2> /dev/null

repo "$TMPROOT/untrusted" 'export MARK=untrusted'
gitq -C "$TMPROOT/untrusted" worktree add "$TMPROOT/wt-untrusted"

mark() { in_shell bash "$1" 'echo "${MARK-unset}"'; }

run_hook wt-same "$TMPROOT/wt-same" env
check "worktree, same file: loads" "$(mark "$TMPROOT/wt-same")" "trusted"
check_match "worktree, same file: no warning" "$(grep -c 'is blocked' "$TMPROOT/err")" "0"

run_hook wt-sub "$TMPROOT/wt-sub/sub" env
check "worktree subdirectory: loads" "$(mark "$TMPROOT/wt-sub/sub")" "trusted"

run_hook wt-changed "$TMPROOT/wt-changed" env
check "worktree, changed file: stays blocked" "$(allowed "$TMPROOT/wt-changed")" "1"
check "worktree, changed file: exports nothing" "$(mark "$TMPROOT/wt-changed")" "unset"
check_match "worktree, changed file: warns" "$(cat "$TMPROOT/err")" "direnv allow"

run_hook wt-denied "$TMPROOT/wt-denied" env
check "worktree, denied file: stays denied" "$(allowed "$TMPROOT/wt-denied")" "2"
check "worktree, denied file: exports nothing" "$(mark "$TMPROOT/wt-denied")" "unset"

run_hook wt-untrusted "$TMPROOT/wt-untrusted" env
check "worktree of a blocked checkout: exports nothing" "$(mark "$TMPROOT/wt-untrusted")" "unset"
check "worktree of a blocked checkout: stays blocked" "$(allowed "$TMPROOT/wt-untrusted")" "1"
check "worktree of a blocked checkout: main untouched" "$(allowed "$TMPROOT/untrusted")" "1"

echo "$((PASS + FAIL)) tests: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
