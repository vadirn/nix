#!/bin/bash
# Tests for direnv-trust.sh
HOOK="$(cd "$(dirname "$0")" && pwd)/direnv-trust.sh"
PASS=0
FAIL=0

TMPROOT=$(mktemp -d)
trap 'rm -rf "$TMPROOT"' EXIT

# direnv keeps its allow list under XDG_DATA_HOME. Scoping it to this run means
# no `direnv allow` below touches the real one.
export XDG_DATA_HOME="$TMPROOT/data"
# With the guard set, /etc/zshenv leaves PATH as each case sets it.
export __NIX_DARWIN_SET_ENVIRONMENT_DONE=1

check() { # desc, actual, expected
  if [ "$2" = "$3" ]; then
    PASS=$((PASS + 1))
  else
    FAIL=$((FAIL + 1))
    echo "FAIL: $1 (got '$2', want '$3')"
  fi
}

gitq() {
  GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 \
    git -c user.name=t -c user.email=t@t "$@" > /dev/null 2>&1
}
repo() { # dir: an .envrc that leaves a mark when it runs
  mkdir -p "$1/sub"
  echo "touch '$TMPROOT/project-code-ran'" > "$1/.envrc"
  touch "$1/sub/.keep"
  gitq -C "$1" init -b main
  gitq -C "$1" add -A
  gitq -C "$1" commit -m init
}
hook() { printf '{"cwd":"%s"}' "$1" | "$HOOK" 2>&1; }
allowed() { (cd "$1" && direnv status --json | jq -r .state.foundRC.allowed); }

repo "$TMPROOT/trusted"
(cd "$TMPROOT/trusted" && direnv allow) 2> /dev/null
for wt in same sub arg changed denied; do
  gitq -C "$TMPROOT/trusted" worktree add "$TMPROOT/wt-$wt"
done
echo '# changed' >> "$TMPROOT/wt-changed/.envrc"
(cd "$TMPROOT/wt-denied" && direnv deny) 2> /dev/null
repo "$TMPROOT/untrusted"
gitq -C "$TMPROOT/untrusted" worktree add "$TMPROOT/wt-untrusted"
mkdir -p "$TMPROOT/plain"

check "new worktree starts blocked" "$(allowed "$TMPROOT/wt-same")" "1"
check "same file: silent" "$(hook "$TMPROOT/wt-same")" ""
check "same file: allowed" "$(allowed "$TMPROOT/wt-same")" "0"

hook "$TMPROOT/wt-sub/sub"
check "from a subdirectory: allowed" "$(allowed "$TMPROOT/wt-sub")" "0"

"$HOOK" "$TMPROOT/wt-arg" < /dev/null
check "directory as an argument: allowed" "$(allowed "$TMPROOT/wt-arg")" "0"

hook "$TMPROOT/wt-changed"
check "changed file: stays blocked" "$(allowed "$TMPROOT/wt-changed")" "1"

hook "$TMPROOT/wt-denied"
check "denied file: stays denied" "$(allowed "$TMPROOT/wt-denied")" "2"

hook "$TMPROOT/wt-untrusted"
check "worktree of a blocked checkout: stays blocked" "$(allowed "$TMPROOT/wt-untrusted")" "1"
hook "$TMPROOT/untrusted"
check "blocked main checkout: stays blocked" "$(allowed "$TMPROOT/untrusted")" "1"

# The hook runs outside the sandbox, so running project code would escape it.
hook "$TMPROOT/trusted"
hook "$TMPROOT/wt-same"
check "never runs the project's code" "$(ls "$TMPROOT" | grep -c project-code-ran)" "0"
(cd "$TMPROOT/wt-same" && direnv export bash) > /dev/null 2>&1
check "the mark appears once direnv does load" "$(ls "$TMPROOT" | grep -c project-code-ran)" "1"

for input in "{\"cwd\":\"$TMPROOT/plain\"}" "{\"cwd\":\"$TMPROOT/missing\"}" '{}' 'not json' ''; do
  out=$(printf '%s' "$input" | "$HOOK" 2>&1)
  check "input '${input:0:12}': exits 0 in silence" "$?$out" "0"
done
out=$(printf '{"cwd":"%s"}' "$TMPROOT/wt-changed" | PATH=/usr/bin:/bin "$HOOK" 2>&1)
check "no direnv: exits 0 in silence" "$?$out" "0"

echo "$((PASS + FAIL)) tests: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
