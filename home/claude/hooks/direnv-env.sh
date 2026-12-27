#!/bin/zsh
# Allow a worktree's .envrc if it matches the main checkout's, then have every
# Bash command source direnv-live.sh, which loads direnv. The allow has to happen
# here: hooks run outside the sandbox, and direnv's allow list is read-only in it.
[[ -n $CLAUDE_ENV_FILE ]] && (( $+commands[direnv] )) || exit 0
cwd=$(jq -r '.cwd // empty' 2>/dev/null) && [[ -d $cwd ]] && cd -q "$cwd"

# A field of the .envrc direnv finds from a directory. allowed: 0 yes, 1 no, 2 denied.
state() { (cd -q "$1" && direnv status --json | jq -r ".state.foundRC.$2 // empty") 2>/dev/null }

rc=$(state . path)
if [[ -n $rc && $(state . allowed) == 1 ]]; then
  top=$(git -C "${rc:h}" rev-parse --show-toplevel 2>/dev/null)
  # The first entry is the main checkout, whichever worktree asks.
  main=$(git -C "${rc:h}" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p')
  twin=$main${rc#$top}
  if [[ -n $top && -n $main && $main != $top ]] && cmp -s "$rc" "$twin" &&
    [[ $(state "${twin:h}" path) == $twin && $(state "${twin:h}" allowed) == 0 ]]; then
    direnv allow "$rc"
  fi
fi

# One line, valid before `&&`: some Claude versions join this file with it.
live=${(qq)${0:a:h}}/direnv-live.sh
line="[ -r $live ] && . $live || true"
grep -qxF -- "$line" "$CLAUDE_ENV_FILE" 2>/dev/null || print -r -- "$line" >> "$CLAUDE_ENV_FILE"

# Load once here too. A build may have to download a flake input, and the sandbox
# denies nix that. nix-direnv caches the result, and any error reaches the hook log.
# Last, because a long build can hit the hook's timeout.
(. "${0:a:h}/direnv-live.sh")
