# shellcheck shell=bash
# Loads direnv into the shell that sources it, bash or zsh. direnv-env.sh lists
# this file in CLAUDE_ENV_FILE, so it runs before every Bash command.
#
# SessionStart and CwdChanged each have their own env file, so one command can
# source this twice. The variable is not exported: the next shell loads afresh.
if [ -z "${__direnv_live_path-}" ]; then
  __direnv_live_path=$PATH
  # With these inherited, direnv says "already loaded" and exports nothing.
  unset DIRENV_DIFF DIRENV_WATCHES DIRENV_DIR DIRENV_FILE IN_NIX_SHELL
  eval "$(
    # A parent can pass nix-darwin's guard without NIX_PATH. `use nix` would then
    # quietly take <nixpkgs> from another channel, so ask a zsh without the guard.
    if [ -z "${NIX_PATH-}" ]; then
      NIX_PATH=$(env -u __NIX_DARWIN_SET_ENVIRONMENT_DONE zsh -c 'print -r -- "$NIX_PATH"' 2> /dev/null < /dev/null)
      if [ -n "$NIX_PATH" ]; then export NIX_PATH; else unset NIX_PATH; fi
    fi
    # Exports go to stdout. Of stderr, only errors get through, so a broken or
    # blocked .envrc explains the missing tools. The inner braces matter, since
    # zsh would otherwise send the exports down the pipe as well.
    {
      { direnv export bash 2>&1 >&3 < /dev/null; } |
        awk '/error [(]ignored[)]/ { next } /error[: ]|failed|not found/ { gsub(/\033\[[0-9;]*m/, ""); print }' |
        tail -n 5 >&2
    } 3>&1
  )"
  # An .envrc that replaces PATH would drop what other hooks added.
  case $PATH in
    *"$__direnv_live_path") ;;
    *) export PATH="$PATH:$__direnv_live_path" ;;
  esac
fi
true
