#!/bin/zsh
# Allow a git worktree's .envrc if it is a byte-identical copy of the main
# checkout's allowed one. direnv ties trust to a path, so each new worktree
# starts out blocked.
#
# Usage: direnv-trust.sh [dir]. Without dir, it reads a hook event's cwd on stdin.
#
# This runs outside the sandbox, where direnv's allow list is writable. So it
# only compares files, and must never load the project: an agent can edit
# shell.nix from inside the sandbox, and loading it here would run that edit.
#
# zsh, so /etc/zshenv supplies PATH where the caller's environment is bare.
dir=${1:-$(jq -r '.cwd // empty' 2>/dev/null)}
[[ -d $dir ]] && cd -q "$dir" || exit 0

# A field of the .envrc direnv finds from a directory. allowed: 0 yes, 1 no, 2 denied.
state() { (cd -q "$1" && direnv status --json | jq -r ".state.foundRC.$2 // empty") 2>/dev/null }

rc=$(state . path)
[[ -n $rc && $(state . allowed) == 1 ]] || exit 0
top=$(git -C "${rc:h}" rev-parse --show-toplevel 2>/dev/null)
# The first entry is the main checkout, whichever worktree asks.
main=$(git -C "${rc:h}" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p')
[[ -n $top && -n $main && $main != $top ]] || exit 0

twin=$main${rc#$top}
if cmp -s "$rc" "$twin" &&
  [[ $(state "${twin:h}" path) == $twin && $(state "${twin:h}" allowed) == 0 ]]; then
  direnv allow "$rc"
fi
exit 0
