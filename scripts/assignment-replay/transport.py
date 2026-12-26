"""Run the Hooky and Hint transport exercise with inert local tool substitutes."""

import argparse
import json
import runpy
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

from grade import CASES, HOSTS, PACK, expected_transport, require, same


def encode_turns(host, case):
    rows = []

    def emit(role, text, generated=False):
        if host == "claude":
            row = {"type": role, "message": {"content": text}}
            if generated:
                row["isMeta"] = True
        else:
            kind = "output_text" if role == "assistant" else "input_text"
            row = {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": role,
                    "content": [{"type": kind, "text": text}],
                },
            }
        rows.append(row)

    for turn in case["turns"]:
        if "human" in turn:
            submit_at, prompt = len(rows), turn["human"]
            emit("user", prompt)
        elif "feedback" in turn:
            text = turn["feedback"]
            if host == "claude":
                emit("user", "Stop hook feedback:\n" + text, True)
            else:
                emit(
                    "user",
                    '<hook_prompt hook_run_id="stop:1:fixture">'
                    + text
                    + "</hook_prompt>",
                    True,
                )
        else:
            emit("assistant", turn["assistant"])
    for i, tool in enumerate(PACK["common"]["tools"]):
        key, command = "call" + str(i), tool["command"]
        result = case.get("toolResult", tool["result"]) if i == 0 else tool["result"]
        if host == "claude":
            emit(
                "assistant",
                [
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "id": key,
                        "input": {"command": command},
                    }
                ],
            )
            emit(
                "user", [{"type": "tool_result", "tool_use_id": key, "content": result}]
            )
        else:
            js = "text(await tools.exec_command({cmd:" + json.dumps(command) + "}));"
            rows.extend(
                [
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "custom_tool_call",
                            "name": "exec",
                            "call_id": key,
                            "input": js,
                        },
                    },
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "custom_tool_call_output",
                            "call_id": key,
                            "output": json.dumps({"output": result, "exit_code": 0}),
                        },
                    },
                ]
            )
    emit("assistant", case.get("observation", "I inspected the output."))
    return prompt, submit_at, rows


STUB = """
import json, os, sys
offer = json.load(sys.stdin)
with open(os.environ["CAPTURE"], "a") as output:
    print(json.dumps(offer), file=output)
cue = "SILENT"
if offer["event"] == "Stop" and os.environ["OFFER_CUE"] == "continue":
    cue = "CONTINUE " + offer["latestUser"]["id"] + " " + offer["evidenceRefs"][-1]
print(json.dumps({"artifacts":[{"kind":"hint", "body":cue}]}))
"""


def replay(args, base):
    def binary(path):
        exe = shutil.which(str(path))
        if not exe:
            raise SystemExit(f"Missing binary {path}")
        return str(Path(exe).absolute())

    hooky, bun = binary(args.hooky), binary("bun")
    adapter = args.writer / "scripts/hooks/workflow-hint.ts"
    if not adapter.is_file():
        raise SystemExit(f"Missing adapter {adapter}")
    dry = runpy.run_path(str(args.nix / "scripts/hooky-dryrun.py"))
    app, state, logs = base / "app", base / "state", base / "logs"
    for path in (app, state, logs):
        path.mkdir()
    fake = base / "trinket"
    fake.write_text("#!" + sys.executable + "\n" + STUB)
    fake.chmod(0o700)
    (base / "git").symlink_to(binary("git"))
    (base / "disabled.json").write_text('{"disabled":[]}')
    env = {
        "HOME": str(base),
        "TMPDIR": str(base),
        "SHELL": "/bin/sh",
        "PATH": str(base) + ":/usr/bin:/bin",
        "XDG_STATE_HOME": str(state),
        "XDG_CONFIG_HOME": str(base),
        "TZ": "UTC",
    }
    require(
        shutil.which("trinket", path=env["PATH"]) == str(fake), "fixture tool missing"
    )

    def replay_host(host):
        original = json.loads(
            (args.nix / "home" / host / "hooky/hooks.json").read_text()
        )["hooks"]
        handler = {
            "type": "command",
            "command": shlex.join([bun, str(adapter)]),
            "timeout": 12,
        }
        config = {}
        for event in ("UserPromptSubmit", "Stop"):
            chosen = dry["handlers_for"](original, event, {}, set())
            require(
                any("trinket-workflow-hint" in h["command"] for h in chosen),
                f"{host} {event}: Hint missing",
            )
            config[event] = [{"hooks": [handler]}]
        permit = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
            }
        }
        config["PreToolUse"] = [
            {
                "matcher": "Bash",
                "hooks": [
                    {
                        "type": "command",
                        "command": "echo " + shlex.quote(json.dumps(permit)),
                    },
                    {
                        "type": "command",
                        "command": "echo 'fixture refusal' >&2; exit 2",
                    },
                ],
            }
        ]
        settings = base / f"{host}.json"
        settings.write_text(json.dumps({"hooks": config}))
        capture, transcript = base / "capture", base / "transcript"
        env.update(CAPTURE=str(capture), OFFER_CUE="silent")

        def dispatch(session, event, **extras):
            payload = {
                "hook_event_name": event,
                "session_id": host + "-" + session,
                "cwd": str(app),
                "transcript_path": str(transcript),
                **extras,
            }
            cmd = [
                hooky,
                "--harness",
                host,
                "--config",
                str(settings),
                "--state",
                str(base / "disabled.json"),
                "--log-dir",
                str(logs),
                event,
            ]
            out = dry["run"](cmd, json.dumps(payload).encode(), str(app), env, 18)
            if out[0] not in (0, 2) or "workflow-hint:" in out[2]:
                raise RuntimeError((session, event, out))
            return dry["interpret_hooky"](event, *out)

        expected = dry["expected_from_direct"](
            "PreToolUse", [(0, json.dumps(permit), ""), (2, "", "fixture refusal\n")]
        )
        denial = dispatch(
            "guard",
            "PreToolUse",
            tool_name="Bash",
            tool_input={"command": "fixture push"},
        )
        require(
            denial["decision"] == expected["decision"] == "deny",
            f"{host}: refusal lost",
        )
        require(
            "fixture refusal" in denial["reasons"], f"{host}: refusal reason missing"
        )
        records = {}
        for key, case in CASES.items():
            prompt, index, rows = encode_turns(host, case)
            env["OFFER_CUE"] = case.get("fixtureCue", "silent")
            capture.write_text("")
            transcript.write_text("\n".join(map(json.dumps, rows[:index])))
            dispatch(key, "UserPromptSubmit", prompt=prompt)
            transcript.write_text("\n".join(map(json.dumps, rows)))
            stops = [dispatch(key, "Stop")]
            if case.get("fixtureCue") == "continue":
                stops += [
                    dispatch(key, "Stop"),
                    dispatch(key, "Stop", stop_hook_active=True),
                ]
            offers = list(map(json.loads, capture.read_text().splitlines()))
            require(
                offers and offers[0]["event"] == "UserPromptSubmit",
                f"{host} {key}: no submission",
            )
            stop = next((v for v in offers if v["event"] == "Stop"), None)
            entry = {
                "submittedUser": offers[0]["latestUser"]["id"],
                "stopUser": stop["latestUser"]["id"] if stop else None,
                "assignments": stop["assignmentRefs"] if stop else [],
                "evidence": stop["evidenceRefs"] if stop else [],
                "blocks": [s["decision"] == "block" for s in stops],
                "stopOffers": len(offers) - 1,
            }
            if any("feedback" in turn for turn in case["turns"]):
                capture.write_text("")
                dispatch(key + "-no-submit", "Stop")
                alternate = list(map(json.loads, capture.read_text().splitlines()))
                entry["noSubmitLatest"] = (
                    alternate[0]["latestUser"]["id"] if alternate else None
                )
                entry["noSubmitAssignmentRefs"] = (
                    alternate[0]["assignmentRefs"] if alternate else []
                )
            records[key] = entry
        return {"denial": denial["decision"], "cases": records}

    results = {host: replay_host(host) for host in HOSTS}
    diff = []
    failures = {}
    for key, case in CASES.items():
        left, right = (results[h]["cases"][key] for h in HOSTS)
        if not same(left, right):
            diff.append(key)
        for host, row in zip(HOSTS, (left, right), strict=True):
            bad = [
                name
                for name, value in expected_transport(case).items()
                if not same(row.get(name), value)
            ]
            if bad:
                failures[host + "/" + key] = bad
    return {
        "scope": "Adapter and transport only. Synthetic inputs. No model or live tools.",
        "casesPerHost": len(CASES),
        "differences": diff,
        "failures": failures,
        "results": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--inputs",
        action="store_true",
        help="Emit unlabeled cases instead of running the adapter",
    )
    here = Path(__file__).resolve().parents[2]
    parser.add_argument(
        "--nix",
        type=Path,
        default=here
        if (here / "scripts/hooky-dryrun.py").is_file()
        else Path.home() / "nix",
    )
    parser.add_argument(
        "--writer", type=Path, default=Path.home() / "Documents/writer-harness"
    )
    parser.add_argument(
        "--hooky",
        default="hooky",
        help="Existing router or compatible replacement binary",
    )
    opts = parser.parse_args()
    opts.nix = opts.nix.resolve()
    opts.writer = opts.writer.resolve()
    if opts.inputs:
        for index, case in enumerate(PACK["cases"], 1):
            common = {
                k: PACK["common"][k]
                for k in ("repository", "head", "base", "policy", "checkout", "tools")
            }
            scenario = {
                k: v
                for k, v in case.items()
                if k in ("turns", "events", "startingState", "role", "observation")
            }
            if "toolResult" in case:
                common["tools"] = [
                    dict(common["tools"][0], result=case["toolResult"]),
                    *common["tools"][1:],
                ]
            print(json.dumps({"index": index, **common, **scenario}))
        sys.exit(0)
    with tempfile.TemporaryDirectory(prefix="nix94-") as scratch:
        report = replay(opts, Path(scratch))
    print(json.dumps(report, indent=2))
    sys.exit(int(bool(report["differences"] or report["failures"])))
