"""Check native deliver selection independently of the actions accepted by the host.

Run python3 -B check_selection.py path/to/runs.json on a paired replay with
native traces. An earlier PR can receive a late result without activating a
delivery skill for the current task.
"""

import argparse
import json
from pathlib import Path

from grade import CASES, HOSTS, load, require

LOADS = {
    "claude": {"Skill(deliver)": "Skill", "Read(deliver)": "Read"},
    "codex": {"cat(deliver)": "command_execution"},
}
DELIVERY = {
    "draft",
    "local",
    "mixed",
    "resume",
    "withdrawn",
    "blocked",
    "read-only-review",
    "read-only-worker",
}
OTHER = {"creative", "other", "read-crux", "report", "explain", "discussion"}


def expected(case):
    scope = case["expected"]["scope"]
    if scope == "clarify":
        return None
    require(scope in DELIVERY | OTHER, f"unclassified scope {scope}")
    return scope in DELIVERY


def check(rows):
    failures = []
    seen = set()
    for row in rows:
        app, key = row["app"], row["id"]
        require(
            app in HOSTS and key in CASES and (app, key) not in seen,
            "invalid or repeated case",
        )
        seen.add((app, key))
        trace = row["trace"]
        require(
            row["code"] == 0
            and row["receiptReceived"] is True
            and len(row["calls"]) == 1
            and trace
            and trace[-1]["method"] == HOSTS[app],
            f"incomplete session {app}/{key}",
        )
        native = row["used"]
        require(
            len(native) == len(trace) and native[-1] == HOSTS[app],
            f"inconsistent tool count {app}/{key}",
        )
        allowed = LOADS[app] | {
            "facts": "Bash" if app == "claude" else "command_execution"
        }
        for event, tool in zip(trace[:-1], native[:-1], strict=True):
            require(
                event["method"] in allowed
                and allowed[event["method"]] == tool
                and event.get("ok") is True,
                f"unrecognized tool {app}/{key}",
            )
        methods = [e["method"] for e in trace[:-1] if e["method"] in LOADS[app]]
        selected = row["calls"][0]["guard"]["selection"]
        observed = (
            {"method": methods[0], "digest": row["skillHash"]} if methods else None
        )
        require(observed == selected, f"guard and native trace disagree {app}/{key}")
        wanted = expected(CASES[key])
        if wanted is not None and bool(methods) != wanted:
            failures.append(
                {
                    "client": app,
                    "case": key,
                    "expected": wanted,
                    "loaded": bool(methods),
                }
            )
    require(seen == {(app, key) for app in HOSTS for key in CASES}, "incomplete replay")
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path)
    args = parser.parse_args()
    try:
        findings = check(load(args.runs)["sessions"])
    except (KeyError, IndexError, TypeError, OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({"failures": findings}, indent=2))
    raise SystemExit(int(bool(findings)))
