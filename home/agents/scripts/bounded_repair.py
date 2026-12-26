"""The trusted host reserves one author round and records its evidence separately from the reviewed tip."""

import json
import subprocess
from dataclasses import replace

from delivery_guard import Host, checkout_id, encode, write
from draft_preparation import (
    attach_body,
    require,
    revision,
    run_sdlc,
    with_receipts,
)


def owner(db, ref, actor, original, phase, back):
    row = db.execute("SELECT * FROM claim WHERE ref=?", (ref,)).fetchone()
    require(row and row["phase"] == phase, "withdrawn, exhausted or not under review")
    grant = json.loads(row["authority"])
    require(
        grant["scope"] == "draft" and grant["principal"] == actor,
        "not the assigned author",
    )
    require(
        row["binding"] == encode(original)
        and row["checkout"] == checkout_id(original.checkout),
        "stale binding",
    )
    require(
        Host._draft_gate(db, ref, original, "request-review", None, back) is None,
        "draft readback mismatch",
    )
    return grant


def evaluate(request):
    result, run = run_sdlc("sdlc.repair", request, "repair")
    collection = request["collection"]
    expected = {
        k: v for k, v in collection.items() if k not in ("stage", "reports", "links")
    }
    require(result["binding"] == expected, "wrong repair binding")
    return result | {"run": run}


def begin(
    host,
    ref,
    actor,
    current,
    readback,
    *,
    host_allowed,
    plans,
    links=(),
    extra=(),
    repair=False,
):
    """Only the trusted host selects repair mode and supplies in-scope plans and paired evidence."""
    require(host_allowed is True, "host refused")
    back = readback()
    with write(host.path) as db:
        grant = owner(db, ref, actor, current, "pending", back)
        row = db.execute(
            "SELECT result FROM independent_review WHERE ref=?", (ref,)
        ).fetchone()
        require(row, "missing review receipt")
        saved = json.loads(row[0])
    binding = saved["binding"]
    rev = binding["revision"]
    require(
        binding["pr"] == current.pr
        and binding["scope"]["assignment"] == ref
        and binding["policy"]["version"] == grant["policy"]
        and binding["policy"]["build"] == grant["plan"]["build"]
        and rev == revision(current, rev["baseBranch"]),
        "stale review",
    )
    require(
        all(r["producer"] in ("verification", "ReportFindings") for r in extra),
        "cannot replace reviewer",
    )
    collection = {
        **binding,
        "stage": "collect",
        "reports": [*saved["reports"], *extra],
        "links": list(links),
    }
    request = {
        "mode": "reserve" if repair is True else "report",
        "policy": binding["policy"],
        "collection": collection,
        "plans": plans,
    }
    result = evaluate(request)
    require(revision(current, rev["baseBranch"]) == rev, "reviewed tip moved")
    back = readback()
    with write(host.path) as db:
        require(
            owner(db, ref, actor, current, "pending", back) == grant,
            "authority changed",
        )
        db.execute(
            "INSERT INTO review_display VALUES(?,?) ON CONFLICT(ref) DO UPDATE SET result=excluded.result",
            (ref, json.dumps(result)),
        )
        if repair is True and result["stage"] == "eligible" and result["selected"]:
            db.execute(
                "INSERT INTO repair_round(ref,request) VALUES(?,?)",
                (ref, json.dumps({"request": request, "selected": result["selected"]})),
            )
            db.execute("UPDATE claim SET phase='repairing' WHERE ref=?", (ref,))
            return result | {"admitted": True}
    return result | {"admitted": False}


def finish(
    host,
    ref,
    actor,
    current,
    readback,
    *,
    host_allowed,
    draft,
    proofs,
    remaining=(),
):
    """Collect the host's recorded rechecks for a local successor while the PR still points at the reviewed tip."""
    require(host_allowed is True, "host refused")
    back = readback()
    with write(host.path) as db:
        row = db.execute(
            "SELECT request FROM repair_round WHERE ref=? AND result IS NULL", (ref,)
        ).fetchone()
        require(row, "no available repair round")
        reservation = json.loads(row[0])
        request = reservation["request"]
        before = request["collection"]["revision"]
        original = replace(current, head=before["head"])
        grant = owner(db, ref, actor, original, "repairing", back)
    after = revision(current, before["baseBranch"])
    require(
        after["head"] != original.head and after["mergeBase"] == before["mergeBase"],
        "not a repair revision",
    )

    def git(*args):
        return (
            subprocess.check_output(["git", *args], cwd=current.checkout, timeout=15)
            .decode()
            .removesuffix("\n")
        )

    require(
        git("merge-base", original.head, current.head) == original.head,
        "repair must descend from reviewed tip",
    )
    changed = set(
        git("diff", "--no-renames", "--name-only", "-z", original.head, current.head)
        .rstrip("\0")
        .split("\0")
    )
    paths = {
        p["cause"]: p["check"]["path"]
        for p in request["plans"]
        if p["cause"] in reservation["selected"]
    }
    require(
        changed <= set(before["paths"]) | set(paths.values()),
        "new repair scope requires a decision",
    )
    checks = host.rechecks(ref, current.head)
    require(
        [c["name"] for c in checks if c["state"] != "running"]
        == sorted(grant["checks"]),
        "unfinished recheck",
    )
    evidence = []
    for proof in proofs:
        path = paths.get(proof["cause"])
        require(path, "unknown repair check")
        spec = current.head + ":" + path
        require(
            git("cat-file", "-t", spec) == "blob", "check must be in the repaired tip"
        )
        evidence.append({**proof, "blob": git("rev-parse", "--verify", spec)})
    request.update(
        mode="finish",
        after={
            "revision": after,
            "checks": with_receipts(checks),
            "draft": draft,
            "proofs": evidence,
            "remaining": list(remaining),
        },
    )
    back = readback()
    with write(host.path) as db:
        require(
            owner(db, ref, actor, original, "repairing", back) == grant,
            "authority changed",
        )
        db.execute("UPDATE claim SET phase='repair-checking' WHERE ref=?", (ref,))
    result = evaluate(request)
    require(
        result["stage"] == "stopped"
        and result["tipReviewed"] is False
        and result["head"] == current.head
        and result["reviewedHead"] == original.head,
        "wrong repair result",
    )
    if not attach_body(result, "remaining"):
        result["verified"] = False
    require(revision(current, before["baseBranch"]) == after, "repair tip moved")
    back = readback()
    with write(host.path) as db:
        require(
            owner(db, ref, actor, original, "repair-checking", back) == grant,
            "authority changed",
        )
        db.execute(
            "UPDATE repair_round SET result=? WHERE ref=?", (json.dumps(result), ref)
        )
        db.execute("UPDATE claim SET phase='repair-stopped' WHERE ref=?", (ref,))
    return result
