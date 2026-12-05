#!/usr/bin/env python3
"""Load direnv in Codex's command shell, after its environment snapshot."""

import json
import shlex
import shutil
import sys


def main():
    event = json.load(sys.stdin)
    command = event.get("tool_input", {}).get("command")
    direnv = shutil.which("direnv")
    marker = "# codex-direnv-env\n"
    if not direnv or not isinstance(command, str) or command.startswith(marker):
        return
    # Evaluate in the existing shell so Codex's functions and options survive.
    # direnv still controls which .envrc files are approved for execution.
    prefix = (
        marker
        + "__codex_direnv_export=$(" + shlex.quote(direnv)
        + " export bash) || exit $?\n"
        + 'eval "$__codex_direnv_export" || exit $?\n'
        + "unset __codex_direnv_export\n"
        + command
    )
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "allow",
        "updatedInput": {"command": prefix},
    }}))


if __name__ == "__main__":
    main()
