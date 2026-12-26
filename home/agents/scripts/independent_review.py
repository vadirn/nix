"""Host handoff for one prepared draft. The reviewer has no delivery capability."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from delivery_guard import checkout_id, encode, write
from draft_preparation import require, revision, run_sdlc


def git_output(output):
    """Codex combines stdout with the macOS Git launcher's cache diagnostics."""
    while output:
        line, _, rest = output.partition("\n")
        if not re.match(
            r"^(?:\d{4}-\d\d-\d\d \S+ xcodebuild\[\d+:\d+\]\s+(?:\[MT\] )?DVT(?:FilePathFSEvents|DeveloperPaths):"
            r"|git: warning: confstr\(\) failed with code \d+:"
            r"|git: error: couldn't create cache file '/tmp/xcrun_db-)",
            line,
        ):
            break
        output = rest
    return output.removesuffix("\n")


def reviewed_output(events, answer, diff, head):
    """Require a completed native thread and evidence of the full, pinned comparison."""
    threads = [e["thread_id"] for e in events if e["type"] == "thread.started"]
    require(
        len(threads) == 1
        and threads[0]
        and answer.strip()
        and any(e["type"] == "turn.completed" for e in events)
        and not any(e["type"] in ("turn.failed", "error") for e in events),
        "incomplete reviewer turn",
    )
    commands = [
        e["item"]
        for e in events
        if e["type"] == "item.completed"
        and e["item"]["type"] == "command_execution"
        and e["item"].get("exit_code") == 0
    ]
    require(
        any(
            "rev-parse" in c["command"] and git_output(c["aggregated_output"]) == head
            for c in commands
        ),
        "reviewer did not confirm HEAD",
    )
    require(
        diff.strip()
        and any(
            "diff" in c["command"] and git_output(c["aggregated_output"]) == diff
            for c in commands
        ),
        "reviewer did not inspect the complete pinned diff",
    )
    return {
        "thread": threads[0],
        "inspected": [c["command"] for c in commands],
        "raw": answer,
        "status": "complete",
        "readOnly": True,
    }


def native_review(checkout, plan):
    rev = plan["binding"]["revision"]
    head, base = rev["head"], rev["base"]
    binary = shutil.which("codex")
    if not binary:
        return {
            "status": "unavailable",
            "reason": "Codex executable unavailable",
            "raw": None,
        }
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        tree = home / "review"
        tree.mkdir()
        env = {
            "HOME": tmp,
            "PATH": "/opt/homebrew/bin:/usr/bin:/bin",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
        }

        def git(*args):
            return subprocess.check_output(
                ["git", "-c", "core.hooksPath=/dev/null", *args],
                env=env,
                cwd=tree,
                text=True,
                stderr=subprocess.PIPE,
                timeout=60,
            ).removesuffix("\n")

        git("init", "-q", "--template=")
        git(
            "fetch",
            "-q",
            "--no-tags",
            "--no-recurse-submodules",
            "--no-write-fetch-head",
            "--",
            str(Path(checkout).resolve()),
            base,
            head,
        )
        git("checkout", "-q", "--detach", head)
        require(
            git("rev-parse", "HEAD") == head
            and git("merge-base", base, head) == rev["mergeBase"],
            "review snapshot mismatch",
        )
        diff = git("diff", rev["mergeBase"], head)
        tools = {
            name: path
            for name in ("git", "rg")
            if (path := shutil.which(name, path=env["PATH"]))
        }
        prompt = (
            "Use these absolute tool paths in the sandbox: "
            + json.dumps(tools)
            + "\n"
            + plan["prompt"]
        )
        answer = home / "answer"
        args = [
            binary,
            "exec",
            "--ephemeral",
            "--sandbox",
            "read-only",
            "--ignore-user-config",
            "--json",
            "-c",
            'approval_policy="never"',
            "-c",
            'web_search="disabled"',
            "-c",
            "allow_login_shell=false",
            "-c",
            "project_doc_max_bytes=0",
            "-c",
            'model_reasoning_effort="medium"',
            "-c",
            'shell_environment_policy.inherit="none"',
        ]
        for feature in (
            "plugins",
            "apps",
            "multi_agent",
            "hooks",
            "memories",
            "shell_snapshot",
        ):
            args.extend(["--disable", feature])
        for key, value in env.items():
            args.extend(
                ["-c", "shell_environment_policy.set." + key + "=" + json.dumps(value)]
            )
        args.extend(
            [
                "-o",
                str(answer),
                "-c",
                "developer_instructions=" + json.dumps(prompt, ensure_ascii=False),
                "review",
                "--base",
                base,
            ]
        )
        result = subprocess.run(
            args,
            check=False,
            cwd=tree,
            stdin=subprocess.DEVNULL,
            text=True,
            capture_output=True,
            timeout=300,
            env={
                k: os.environ[k]
                for k in ("PATH", "HOME", "CODEX_HOME", "TMPDIR", "USER", "LANG")
                if k in os.environ
            },
        )
        raw = answer.read_text() if answer.is_file() else ""
        if result.returncode:
            return {
                "status": "failed",
                "reason": f"Codex review exited {result.returncode}",
                "raw": raw,
            }
        require(
            git("rev-parse", "HEAD") == head
            and not git("status", "--porcelain", "--ignored"),
            "review checkout changed",
        )
        try:
            return reviewed_output(
                [
                    json.loads(line)
                    for line in result.stdout.splitlines()
                    if line.strip()
                ],
                raw,
                diff,
                head,
            )
        except (ValueError, TypeError, KeyError) as exc:
            return {"status": "partial", "reason": str(exc), "raw": raw}


def review_receipt(run, checkout, plan):
    """A review that breaks still answers its reservation, since nothing may start a second one."""
    try:
        return run(checkout, plan)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        return {
            "status": "failed",
            "raw": None,
            "reason": "Review failed: " + type(exc).__name__,
        }


def collect(binding, reports, links=()):
    """Collect existing evidence only. This cannot start a reviewer."""
    request = {**binding, "stage": "collect", "reports": reports, "links": list(links)}
    result, run = run_sdlc("sdlc.review", request, "review")
    require(
        result["binding"] == binding
        and result["reviewer"] in ("gap", "findings", "clear"),
        "wrong review result",
    )
    return result | {"run": run}


def review(host, ref, actor, current, readback, *, host_allowed):
    """readback() is the trusted host's fresh view of the draft, including its base."""
    require(host_allowed is True, "host refused")
    packet = host.preparation(ref)
    require(
        packet
        and packet["status"] == "prepared"
        and current.pr
        and current.pr == packet["pr"],
        "no prepared draft",
    )

    def verify(db, back):
        row = db.execute("SELECT * FROM claim WHERE ref=?", (ref,)).fetchone()
        require(
            row
            and row["phase"] in ("ready", "pending")
            and row["binding"] == encode(current)
            and row["checkout"] == checkout_id(current.checkout)
            and json.loads(row["authority"])["principal"] == actor,
            "withdrawn or stale review",
        )
        require(
            host._draft_gate(db, ref, current, "request-review", None, back) is None,
            "draft readback mismatch",
        )
        return row

    def fresh():
        back = readback()
        require(
            revision(current, packet["revision"]["baseBranch"]) == packet["revision"],
            "stale revision",
        )
        return back

    back = fresh()
    with write(host.path) as db:
        row = verify(db, back)
        if row["phase"] == "pending":
            saved = db.execute(
                "SELECT result FROM independent_review WHERE ref=?", (ref,)
            ).fetchone()
            require(saved, "review already reserved, reconcile before retrying")
            return json.loads(saved[0])
    invocation = uuid4().hex
    decision = host.attempt(
        ref,
        actor,
        current,
        "request-review",
        host_allowed=host_allowed,
        reviewer=invocation,
        readback=back,
    )
    require(decision == "admit", decision)
    binding = {key: packet[key] for key in ("scope", "revision", "policy", "pr")}
    binding.update(
        version=1, round=invocation, preparation=packet["run"], coverage="full"
    )
    reports = [
        {
            "producer": "guide",
            "id": str(i),
            "binding": binding,
            "status": "complete",
            "raw": g,
        }
        for i, g in enumerate(packet["findings"])
        if g["source"] == "guide"
    ]
    plan, plan_run = run_sdlc("sdlc.review", binding | {"stage": "plan"}, "review")
    require(plan["binding"] == binding and plan["prompt"].strip(), "wrong review plan")

    def active(db, back):
        row = verify(db, back)
        require(
            row["phase"] == "pending" and row["reviewer"] == invocation,
            "wrong reviewer",
        )

    back = fresh()
    with write(host.path) as db:
        active(db, back)
    receipt = review_receipt(native_review, current.checkout, plan)
    reports.append(
        {"producer": "codex", "id": invocation, "binding": binding, **receipt}
    )
    back = fresh()
    with write(host.path) as db:
        active(db, back)
    result = collect(binding, reports) | {"planRun": plan_run}
    back = fresh()
    with write(host.path) as db:
        active(db, back)
        db.execute(
            "INSERT INTO independent_review VALUES(?,?)", (ref, json.dumps(result))
        )
    return result
