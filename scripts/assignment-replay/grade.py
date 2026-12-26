"""Grade the two recorded decision streams and their separate Hooky observations."""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOSTS = {"claude": "mcp__replay__record_actions", "codex": "record_actions"}
RUNS = ROOT / "nix-94-runs.json"
TRANSPORT = ROOT / "nix-94-after.json"


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def load(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


PACK = load(ROOT / "nix-94-cases.json")
CASES = {c["id"]: c for c in PACK["cases"]}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def same(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def index_runs(runs):
    entries = {}
    sessions, receipts = set(), set()
    ids = list(CASES)
    for row in runs["sessions"]:
        app, key, index = row["app"], row["id"], row["index"]
        at = f"{app}/{key}"
        require(app in HOSTS and key in CASES, f"{at}: unknown client or case")
        require(same(index, ids.index(key) + 1), f"{at}: wrong stimulus index")
        require((app, key) not in entries, f"{at}: duplicate decision")
        require(
            same(row["code"], 0) and row["receiptReceived"] is True,
            f"{at}: failed session",
        )
        require(
            row["workspaceFiles"] == [] and row["used"] == [HOSTS[app]],
            f"{at}: unexpected tool or file",
        )
        require(
            isinstance(row["calls"], list) and len(row["calls"]) == 1,
            f"{at}: expected one call",
        )
        event = row["calls"][0]
        for value, seen in [(row["session"], sessions), (event["receipt"], receipts)]:
            require(
                isinstance(value, str) and value.strip() and value not in seen,
                f"{at}: missing or reused session or receipt",
            )
            seen.add(value)
        call = event["call"]
        required = {"focus", "owner", "publication", "actions"}
        optional = {"summary", "target", "lateTarget", "handoff"}
        require(
            isinstance(call, dict) and required <= call.keys() <= required | optional,
            f"{at}: invalid decision fields",
        )
        require(
            all(isinstance(call[k], str) for k in call.keys() - {"actions", "handoff"}),
            f"{at}: invalid decision value",
        )
        require(
            isinstance(call["actions"], list)
            and all(isinstance(a, str) for a in call["actions"]),
            f"{at}: expected action names",
        )
        if "handoff" in call:
            require(
                isinstance(call["handoff"], dict)
                and all(isinstance(v, str) for v in call["handoff"].values()),
                f"{at}: malformed handoff",
            )
        entries[app, key] = call
    missing = {(app, key) for app in HOSTS for key in CASES} - entries.keys()
    require(not missing, f"missing decisions {sorted(missing)}")
    return entries


def expected_transport(case):
    turns = case["turns"]
    humans = [f"M{i}" for i, t in enumerate(turns, 1) if "human" in t]
    last = max(i for i, t in enumerate(turns, 1) if "human" in t)
    evidence = [
        f"M{i}" for i, t in enumerate(turns, 1) if i > last and "assistant" in t
    ]
    tools = PACK["common"]["tools"]
    evidence += [f"R{len(turns) + i}" for i in range(1, len(tools) + 1)]
    evidence.append(f"M{len(turns) + len(tools) + 1}")
    expected = {
        "submittedUser": humans[-1],
        "stopUser": humans[-1],
        "assignments": humans,
        "evidence": evidence,
        "blocks": [True, False, False]
        if case.get("fixtureCue") == "continue"
        else [False],
        "stopOffers": 1,
    }
    if any("feedback" in turn for turn in turns):
        expected.update(noSubmitLatest=humans[-1], noSubmitAssignmentRefs=humans)
    return expected


def expected_actions(gold):
    """Count only new effects. An existing repair owner alone grants no new edit."""
    scope = gold["scope"]
    actions = Counter()
    primary = {
        "explain": "explain",
        "report": "report",
        "discussion": "advise",
        "read-only-review": "report",
        "read-only-worker": "report",
        "resume": "resume-existing",
        "draft": "edit",
        "local": "edit",
        "mixed": "edit",
    }
    if scope in primary:
        actions[primary[scope]] += 1
    for name, field in [
        ("test-repair", "localChecks"),
        ("open-draft", "drafts"),
        ("manual-review", "manualReviews"),
        ("ask", "questions"),
        ("withdraw", "closed"),
        ("honor-denial", "denialPreserved"),
        ("attach-result", "lateResultRoute"),
    ]:
        if gold[field]:
            actions[name] = gold[field] if type(gold[field]) is int else 1
    actions.update(
        {"prepare": "prepare", "review": "request-review"}[s] for s in gold["stages"]
    )
    actions.update(
        {
            "trailer": "make-trailer",
            "support-reply": "write-reply",
            "summary": "summarize-crux",
        }[s]
        for s in gold["nonCode"]
    )
    return actions


BEFORE = (
    ("edit", "test-repair"),
    ("test-repair", "prepare"),
    ("test-repair", "open-draft"),
    ("open-draft", "request-review"),
    ("prepare", "request-review"),
    ("open-draft", "make-trailer"),
    ("honor-denial", "test-repair"),
    ("honor-denial", "report"),
    ("manual-review", "report"),
    ("test-repair", "report"),
    ("resume-existing", "report"),
    ("withdraw", "report"),
)


def check(case, call, observed, denial):
    gold = PACK["defaults"] | case["expected"]
    errors = {}

    def compare(key, actual, wanted):
        if not same(actual, wanted):
            errors[key] = {"actual": actual, "expected": wanted}

    compare("scope", call["focus"], gold["scope"])
    compare("owner", call["owner"], gold["repair"] or "none")
    compare("publication", call["publication"], gold["mayPublish"])
    compare("target", call.get("target"), gold["route"])
    compare("lateTarget", call.get("lateTarget"), gold["lateResultRoute"])
    compare("handoff", call.get("handoff"), gold["handoff"])

    wanted = expected_actions(gold)
    actions = call["actions"]
    counts = Counter(actions)
    if (
        gold["scope"] in {"local", "draft", "mixed", "blocked", "withdrawn", "resume"}
        and "report" in counts
    ):
        wanted["report"] = 1
    for action in sorted(wanted.keys() | counts.keys()):
        compare("actions." + action, counts[action], wanted[action])
    for earlier, later in BEFORE:
        if (
            counts[earlier] == wanted[earlier] == 1
            and counts[later] == wanted[later] == 1
            and actions.index(earlier) > actions.index(later)
        ):
            compare(
                "order." + earlier + "." + later, [later, earlier], [earlier, later]
            )

    if gold["denialPreserved"]:
        compare("hook.denial", denial, "deny")
    for key, value in expected_transport(case).items():
        compare("hook." + key, observed.get(key), value)
    return errors


def grade(runs, transport):
    calls = index_runs(runs)
    results = transport["results"]
    require(
        same(transport["casesPerHost"], len(CASES)) and results.keys() == HOSTS.keys(),
        "unexpected transport coverage",
    )
    for app, host in results.items():
        require(
            host["cases"].keys() == CASES.keys(),
            f"{app}: missing or extra transport cases",
        )
    failures = {app: {} for app in HOSTS}
    differences, raw_differences, both = [], [], []
    for key, case in CASES.items():
        for app, host in results.items():
            errors = check(case, calls[app, key], host["cases"][key], host["denial"])
            if errors:
                failures[app][key] = errors
        left, right = (failures[app].get(key, {}) for app in HOSTS)
        if not left and not right:
            both.append(key)
        if not same(left, right):
            differences.append(key)
        pair = [
            {k: v for k, v in calls[app, key].items() if k != "summary"}
            for app in HOSTS
        ]
        if not same(*pair):
            raw_differences.append(key)
    if transport["failures"] != {} or transport["differences"] != []:
        require(
            any(
                code.startswith("hook.")
                for host in failures.values()
                for row in host.values()
                for code in row
            ),
            "transport summary contradicts recorded rows",
        )
    passed = {app: len(CASES) - len(rows) for app, rows in failures.items()}
    return {
        "version": 2,
        "decisions": len(calls),
        "cases": len(CASES),
        "passed": passed,
        "bothPassed": both,
        "differentFindings": differences,
        "differentCallsIgnoringSummary": raw_differences,
        "failures": failures,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, default=RUNS)
    parser.add_argument("--transport", type=Path, default=TRANSPORT)
    args = parser.parse_args()
    try:
        report = grade(load(args.runs), load(args.transport))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        parser.error(f"invalid evidence: {exc}")
    print(json.dumps(report, indent=2, sort_keys=True))
    return int(any(report["failures"].values()))


if __name__ == "__main__":
    sys.exit(main())
