"""Host side of sdlc.prepare. Only the host supplies the binding and check receipts."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from delivery_guard import checkout_id, encode, write

COMPOSER = Path(__file__).resolve().parents[1] / "plugins/vdrn/skills/git/pr-body.py"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def revision(current, base_branch):
    def git(*args):
        return (
            subprocess.check_output(["git", *args], cwd=current.checkout, timeout=10)
            .decode()
            .removesuffix("\n")
        )

    origin = git("remote", "get-url", "origin").removesuffix(".git")
    require(
        origin
        in {
            f"https://github.com/{current.repository}",
            f"git@github.com:{current.repository}",
        },
        "wrong repository",
    )
    require(git("branch", "--show-current") == current.branch, "wrong branch")
    require(
        not git("status", "--porcelain", "--untracked-files=normal"),
        "commit or reconcile the working tree first",
    )
    root = Path(current.checkout)
    require(
        not any(
            entry[0].islower() or (entry[0] == "S" and (root / entry[2:]).exists())
            for entry in git("ls-files", "-v", "-z", ":/").split("\0")
            if entry
        ),
        "clear the assume-unchanged and skip-worktree flags first",
    )
    git("check-ref-format", "refs/heads/" + base_branch)
    base = git("rev-parse", "--verify", f"refs/remotes/origin/{base_branch}^{{commit}}")
    head = git("rev-parse", "--verify", "HEAD^{commit}")
    require((base, head) == (current.base, current.head), "stale revision")
    merge_base = git("merge-base", base, head)
    paths = git("diff", "--no-ext-diff", "--name-only", "-z", merge_base, head).rstrip(
        "\0"
    )
    return {
        "baseBranch": base_branch,
        "base": base,
        "head": head,
        "mergeBase": merge_base,
        "paths": paths.split("\0") if paths else [],
    }


def trinket(*args, body=None):
    raw = subprocess.run(
        ["trinket", *args, "--json"],
        input=body,
        text=True,
        capture_output=True,
        timeout=60,
        check=True,
    )
    return json.loads(raw.stdout)


def run_sdlc(workflow, request, output):
    build = request["policy"]["build"]
    installed = [p for p in trinket("packages")["packages"] if p["name"] == "sdlc"]
    require(
        len(installed) == 1 and installed[0]["hash"] == build,
        "approved SDLC build unavailable",
    )
    result = trinket("run", workflow, "-", "--wait", body=json.dumps(request))
    return read_result(workflow, request, output, result)


def read_result(workflow, request, output, result):
    build = request["policy"]["build"]
    run = result["run"]
    require(
        run["pipeline"] == workflow and run["status"] == "finished",
        workflow + " did not finish",
    )

    def artifact(kind):
        matches = [
            a
            for a in result["artifacts"]
            if a["kind"] == kind and a["run_id"] == run["id"]
        ]
        require(len(matches) == 1, "expected one " + kind)
        return json.loads(matches[0]["body"])

    require(
        artifact("plan")["package"]["hash"] == build,
        "package changed during submission",
    )
    require(artifact("input") == request, "wrong workflow input")
    return artifact(output), run["id"]


def run_package(request):
    packet, run_id = run_sdlc("sdlc.prepare", request, "preparation")
    return validate_packet(request, packet, run_id)


def validate_packet(request, packet, run_id):
    require(
        packet["schema"] == 1 and packet["status"] in {"prepared", "blocked"},
        "unsupported preparation",
    )
    for key in ("scope", "revision", "policy", "checks"):
        require(packet[key] == request[key], "wrong " + key)
    packet["run"] = run_id
    return packet


def compose(draft):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        args = [sys.executable, str(COMPOSER), "compose"]
        for section in ("description", "guide", "verification"):
            file = root / section
            file.write_bytes(draft[section].encode())
            args.extend(["--" + section, str(file)])
        out = root / "pr.md"
        done = subprocess.run(
            [*args, "--out", str(out)],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        require(not done.returncode, done.stderr.strip())
        return out.read_bytes().decode()


def attach_body(packet, gaps):
    """A body that cannot be composed is one more gap. The evidence stays."""
    try:
        packet["body"] = compose(packet["draft"])
        return True
    except (ValueError, subprocess.TimeoutExpired) as exc:
        packet["body"] = ""
        packet[gaps] = [*packet.get(gaps, []), "No description: " + str(exc)]
        return False


def with_receipts(checks):
    """A receipt that is not a JSON object counts as missing."""
    parsed = []
    for check in checks:
        try:
            value = json.loads(check["receipt"] or "null")
        except json.JSONDecodeError:
            value = None
        parsed.append(check | {"receipt": value if isinstance(value, dict) else None})
    return parsed


def authority(db, ref, actor, current):
    row = db.execute("SELECT * FROM claim WHERE ref=?", (ref,)).fetchone()
    require(row and row["phase"] == "draft", "draft unavailable or already prepared")
    require(
        row["binding"] == encode(current)
        and row["checkout"] == checkout_id(current.checkout),
        "stale binding",
    )
    grant = json.loads(row["authority"])
    require(
        grant["principal"] == actor and grant["scope"] == "draft",
        "not the assigned author",
    )
    plan = grant.get("plan")
    require(
        plan
        and len(grant["conditions"]) == len(plan["methods"])
        and all(plan["methods"]),
        "missing evidence plan",
    )
    saved = db.execute("SELECT packet FROM preparation WHERE ref=?", (ref,)).fetchone()
    require(
        not saved or json.loads(saved[0])["status"] != "prepared",
        "reuse the existing preparation",
    )
    return grant


def prepare(host, ref, actor, current, draft, *, host_allowed):
    """Call once after the runner settles its checks. Persist gaps as well as successes."""
    require(host_allowed is True, "host refused")
    request, grant, settled = preparation_request(host, ref, actor, current, draft)
    packet = run_package(request)
    return save_preparation(host, ref, actor, current, request, packet, grant, settled)


def preparation_request(host, ref, actor, current, draft):
    with write(host.path) as db:
        grant = authority(db, ref, actor, current)
    plan = grant["plan"]
    settled = host.checks(ref)
    require(
        sorted(grant["checks"]) == [c["name"] for c in settled], "changed check plan"
    )
    claims = [
        {"condition": c, "kind": methods[0], "extra": methods[1:]}
        for c, methods in zip(grant["conditions"], plan["methods"], strict=True)
    ]
    request = {
        "scope": {
            "assignment": ref,
            "work": grant["work"],
            "repository": current.repository,
            "branch": current.branch,
            "exclusions": grant["exclusions"],
            "claims": claims,
        },
        "revision": revision(current, plan["base_branch"]),
        "policy": {
            "version": grant["policy"],
            "mode": plan["mode"],
            "build": plan["build"],
        },
        "checks": with_receipts(settled),
        "draft": draft,
    }
    return request, grant, settled


def save_preparation(host, ref, actor, current, request, packet, grant, settled):
    if not attach_body(packet, "gaps"):
        packet["status"] = "blocked"
    require(
        revision(current, request["revision"]["baseBranch"]) == request["revision"],
        "revision changed during preparation",
    )
    with write(host.path) as db:
        require(
            authority(db, ref, actor, current) == grant, "permission or policy changed"
        )
        require(host.checks(ref) == settled, "checks changed")
        db.execute(
            "INSERT INTO preparation(ref,packet) VALUES (?,?) ON CONFLICT(ref) DO UPDATE SET packet=excluded.packet",
            (ref, json.dumps(packet)),
        )
    return packet | {"pr": None}


def for_publication(host, ref, actor, current, directory, *, host_allowed):
    """Reserve the handoff once. Only /git pr publishes the returned file."""
    require(host_allowed is True, "host refused")
    packet = host.preparation(ref)
    require(
        packet and packet["status"] == "prepared" and packet["pr"] is None,
        "no current preparation",
    )
    require(
        revision(current, packet["revision"]["baseBranch"]) == packet["revision"],
        "revision changed",
    )
    path = Path(directory) / "pr.md"
    require(not path.exists(), "artifact directory already used")
    partial = path.with_suffix(".partial")
    with partial.open("xb") as out:
        out.write(packet["body"].encode())
    try:
        decision = host.attempt(
            ref, actor, current, "prepare", host_allowed=host_allowed
        )
        require(decision == "admit", decision)
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
    return packet["draft"]["title"], path
