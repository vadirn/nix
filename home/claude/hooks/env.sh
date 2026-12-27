# shellcheck shell=bash
# Claude sources this before every Bash command, in bash or zsh, because
# settings.json names it in CLAUDE_ENV_FILE. It runs inside the sandbox.

# Load direnv. With these inherited, it says "already loaded" and exports nothing.
unset DIRENV_DIFF DIRENV_WATCHES DIRENV_DIR DIRENV_FILE IN_NIX_SHELL
# Exports go to stdout. Of stderr, only errors get through, so a broken or
# blocked .envrc explains the missing tools. The inner braces matter, since zsh
# would otherwise send the exports down the pipe as well.
eval "$(
  {
    { direnv export bash 2>&1 >&3 < /dev/null; } |
      awk '/error [(]ignored[)]|SQLite database .* is busy/ { next } /error[: ]|failed|not found/ { gsub(/\033\[[0-9;]*m/, ""); print }' |
      tail -n 5 >&2
  } 3>&1
)"

# The sandbox's ssh needs the nc shim in here to come before /usr/bin/nc.
export PATH="$HOME/.claude/bin:$PATH"
