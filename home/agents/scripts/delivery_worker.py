"""One short pass over the assigned drafts. launchd starts it, and it exits when nothing can move.

It accepts requests from the inbox, runs each assignment's checks, then drives the
saved stages: prepare, publish one draft, review it once and collect the result.
A refusal or an unknown effect waits for the owner. Only a failed read is repeated.
"""

import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import time
from dataclasses import asdict
from pathlib import Path

import check_runner
import deliver
import independent_review
import reconsider
import stage_recovery as stages
import visual_checks
from delivery_guard import DraftPlan, Grant, Host, Snapshot, review_binding, write
from draft_preparation import require, revision

NIX = Path.home() / "nix"
POLICY = "home/agents/delivery/repositories.json"
FIELDS = (
    "url,number,state,isDraft,baseRefName,baseRefOid,headRefName,headRefOid,title,body"
)
KINDS = {"fix", "behavior", "refactor"}
EXTRA = {"agreement", "recovery"}
TOOLS = ("git", "gh", "codex", "trinket-next", "trinket-git-message")
FRESH = 86400
PASS_SECONDS = 120
MAX_FAILURES = 8


def run(*args, cwd=None, body=None, timeout=60, env=None):
    return subprocess.run(
        args,
        cwd=cwd,
        input=body,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=True,
        env=env,
    ).stdout.strip()


def tail(error):
    text = getattr(error, "stderr", None) or getattr(error, "stdout", None) or ""
    if isinstance(text, bytes):
        text = text.decode(errors="replace")
    return " ".join(text.split())[-400:] or type(error).__name__


class GitHub:
    """The one destination. Each method is one bounded call."""

    def __init__(self, checkout, repository, branch, base_branch):
        self.checkout = checkout
        self.repository = repository
        self.branch = branch
        self.base_branch = base_branch

    def base(self):
        """The parent's tip on GitHub now, without moving any local ref."""
        ref = "refs/heads/" + self.base_branch
        found = run("git", "ls-remote", "origin", ref, cwd=self.checkout)
        require(found.endswith("\t" + ref), f"{self.base_branch} is not on GitHub")
        return found.split()[0]

    def read(self, number=None):
        repo = ("--repo", self.repository)
        if number:
            return json.loads(
                run("gh", "pr", "view", str(number), *repo, "--json", FIELDS)
            )
        rows = json.loads(
            run(
                *("gh", "pr", "list", *repo, "--head", self.branch, "--state", "all"),
                *("--limit", "50", "--json", FIELDS + ",isCrossRepository"),
            )
        )
        rows = [r for r in rows if not r.pop("isCrossRepository")]
        require(len(rows) < 2, "several PRs already used this branch")
        return rows[0] if rows else None

    def create(self, title, file):
        return [
            *("gh", "pr", "create", "--repo", self.repository),
            *("--base", self.base_branch, "--head", self.branch),
            *("--title", title, "--body-file", str(file), "--draft"),
        ]

    def check_text(self, title, file):
        """The same check a chat's `gh pr create` passes through. It answers only to refuse."""
        answer = run(
            "trinket-git-message",
            cwd=self.checkout,
            timeout=130,
            body=json.dumps(
                {
                    "hook_event_name": "PreToolUse",
                    "tool_name": "Bash",
                    "session_id": "delivery-worker",
                    "cwd": self.checkout,
                    "tool_input": {"command": shlex.join(self.create(title, file))},
                }
            ),
        )
        if answer:
            reason = json.loads(answer)["hookSpecificOutput"]
            raise ValueError(
                "PR text refused: " + reason["permissionDecisionReason"][:600]
            )

    def push(self, head):
        """Push the checked commit, whatever the branch holds by now. CLAUDECODE=1 keeps
        the push gate on. The repository's own hooks are branch code, so they stay off."""
        run(
            *("git", "-c", "core.hooksPath=/dev/null", "push", "origin"),
            f"{head}:refs/heads/{self.branch}",
            cwd=self.checkout,
            timeout=300,
            env=os.environ | {"CLAUDECODE": "1", "GIT_TERMINAL_PROMPT": "0"},
        )

    def publish(self, title, file):
        run(*self.create(title, file), cwd=self.checkout)
        for _ in range(15):
            if self.read():
                return
            time.sleep(2)


def approved(nix=NIX):
    """The rules as merged. An edit in a working tree approves nothing."""
    return json.loads(
        run("git", "show", f"refs/remotes/origin/main:{POLICY}", cwd=nix, timeout=10)
    )


def notify(title, text):
    subprocess.run(
        [
            "/usr/bin/osascript",
            *("-e", "on run argv"),
            *(
                "-e",
                "display notification (item 2 of argv) with title (item 1 of argv)",
            ),
            *("-e", "end run", title, text[:200]),
        ],
        check=False,
        capture_output=True,
        timeout=10,
    )


def readiness(rules, state):
    """Look before any step that is spent once. None means ready."""
    if missing := [t for t in TOOLS if not shutil.which(t)]:
        return "missing " + ", ".join(missing)
    store = Path.home() / "Library/Application Support/Solo/packages/sdlc"
    build = rules["sdlc"]
    try:
        installed = (store / "current").read_text().strip()
    except OSError:
        installed = None
    if installed != build or not (store / build / "record.json").is_file():
        return f"sdlc {build[:12]} is not the build installed in trinket-next's store"
    for repository in rules["repositories"].values():
        checks = [rule["run"] for rule in repository["checks"].values()]
        for command in [*checks, repository.get("install")]:
            if command and not shutil.which(command[0], path=check_runner.TOOLS):
                return f"missing {command[0]}, which a check runs"
    for problem, args in (
        ("GitHub is signed out or out of reach", ("gh", "api", "user", "--silent")),
        ("Codex is signed out", ("codex", "login", "status")),
    ):
        try:
            run(*args, timeout=20)
        except (OSError, subprocess.SubprocessError):
            return problem
    room = state / "probe"
    room.mkdir(exist_ok=True)
    code, output = check_runner.contained(room.resolve(), ["/usr/bin/true"], room, 20)
    return None if code == 0 else "the check sandbox does not start: " + output[-200:]


class Withdrawn(Exception):
    """The assignment ended while this pass worked on it."""


def asked(turn):
    """When the person sent the prompt that `turn` names."""
    return float(turn.split(":")[-2])


class Worker:
    def __init__(
        self,
        host,
        rules,
        *,
        state,
        inbox,
        github=GitHub,
        review=independent_review.native_review,
        compare=reconsider.compare,
        invoke=stages.client,
        ready=readiness,
        tell=notify,
        check=check_runner.run,
        pause=1.0,
    ):
        self.host, self.rules, self.state, self.inbox = host, rules, state, inbox
        self.github, self.review, self.invoke = github, review, invoke
        self.compare = compare
        self.ready, self.tell, self.check, self.pause = ready, tell, check, pause
        with write(host.path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS delivery_job(
                ref TEXT PRIMARY KEY, turn TEXT NOT NULL, spec TEXT NOT NULL,
                attention TEXT, outcome TEXT, withdrawn INTEGER NOT NULL DEFAULT 0,
                rerun TEXT, failures INTEGER NOT NULL DEFAULT 0,
                retry_at REAL NOT NULL DEFAULT 0, withdrawn_at REAL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS delivery_request(
                id TEXT PRIMARY KEY, accepted INTEGER NOT NULL, answer TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS delivery_receipt(
                id TEXT PRIMARY KEY, passed INTEGER NOT NULL, receipt TEXT NOT NULL)""")
            db.execute("CREATE TABLE IF NOT EXISTS delivery_worker(note TEXT)")

    def rows(self, sql, *values):
        with write(self.host.path) as db:
            return [dict(r) for r in db.execute(sql, values)]

    def set(self, ref, **values):
        names = ",".join(f"{k}=?" for k in values)
        with write(self.host.path) as db:
            db.execute(
                f"UPDATE delivery_job SET {names} WHERE ref=?", (*values.values(), ref)
            )

    # Requests

    def take_requests(self):
        for file in sorted(self.inbox.glob("*.json"), key=lambda f: f.stat().st_mtime):
            key = file.stem
            if not self.rows("SELECT 1 FROM delivery_request WHERE id=?", key):
                try:
                    require(not file.is_symlink(), "not a request file")
                    require(file.stat().st_size < 1_000_000, "request too large")
                    accepted, answer = True, self.answer(json.loads(file.read_text()))
                except subprocess.SubprocessError as exc:
                    accepted, answer = False, "Refused: " + tail(exc)
                except sqlite3.OperationalError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    # One bad file must not stop every other assignment.
                    accepted, answer = False, f"Refused: {exc or type(exc).__name__}"
                with write(self.host.path) as db:
                    db.execute(
                        "INSERT INTO delivery_request VALUES(?,?,?)",
                        (key, accepted, answer),
                    )
            file.unlink()

    def answer(self, request):
        client, session, at = (request[k] for k in ("client", "session", "at"))
        now = time.time()
        require(isinstance(client, str) and isinstance(session, str), "unknown chat")
        require(type(at) in (int, float) and at <= now, "wrong request time")
        turn = deliver.latest_prompt(client, session, at, self.state)
        require(turn, "no prompt from a person is on record for this chat")
        require(asked(turn) > now - FRESH, "that prompt is a day old")
        if request["action"] == "assign":
            return self.assign(request, turn, f"{client}:{session}")
        job = self.rows("SELECT * FROM delivery_job WHERE ref=?", request["ref"])
        require(job, "unknown assignment")
        ref = request["ref"]
        if request["action"] == "withdraw":
            self.host.cancel(ref)
            self.set(ref, withdrawn=1, withdrawn_at=at, attention=None)
            return f"Withdrew {ref}. Its checkout is free."
        require(request["action"] == "retry", "unknown action")
        require(job[0]["attention"], "this assignment is not waiting")
        # The retry covers the check that is interrupted now, and only its next run.
        stuck = [c["id"] for c in self.host.checks(ref) if c["state"] == "running"]
        rerun = stuck[0] if stuck else None
        self.set(ref, attention=None, failures=0, retry_at=0, rerun=rerun)
        return f"{ref} will be tried again."

    def assign(self, request, turn, principal):
        checkout = Path(request["checkout"]).resolve(strict=True)

        def git(*args):
            return run("git", *args, cwd=checkout, timeout=20)

        checkout = Path(git("rev-parse", "--show-toplevel")).resolve()
        origin = git("remote", "get-url", "origin").removesuffix(".git")
        match = re.fullmatch(
            r"(?:https://github\.com/|git@github\.com:)([\w.-]+/[\w.-]+)", origin
        )
        require(match, "origin is not a GitHub repository")
        repository = match[1]
        rules = self.rules["repositories"].get(repository)
        require(rules, f"no approved checks for {repository}")
        branch, base_branch = git("branch", "--show-current"), request["base_branch"]
        require(branch and branch not in ("main", "master"), "use a feature branch")
        require(isinstance(base_branch, str) and base_branch != branch, "wrong base")
        git("check-ref-format", "refs/heads/" + base_branch)
        base = git("rev-parse", "--verify", f"refs/remotes/origin/{base_branch}")
        head = git("rev-parse", "HEAD")
        snapshot = Snapshot(repository, str(checkout), branch, base, head)
        remote = self.github(str(checkout), repository, branch, base_branch)
        require(
            remote.base() == base,
            f"{base_branch} moved on GitHub. Fetch it, then assign again",
        )
        found = revision(snapshot, base_branch)
        require(found["paths"], "nothing to deliver")

        work = request.get("work")
        require(
            work is None or re.fullmatch(r"[A-Z]+-[A-Z0-9]+", work), "wrong work item"
        )
        spec = self.specification(request, rules, found, checkout)
        digest = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
        ref = (
            f"{work or branch.split('/')[-1]}-"
            + (
                hashlib.sha256(
                    json.dumps([turn, repository, branch, base, head, digest]).encode()
                ).hexdigest()[:8]
            )
        )
        grant = Grant(
            ref,
            principal,
            turn,
            "draft",
            work,
            tuple(c["text"] for c in spec["conditions"]),
            tuple(spec["exclusions"]),
            "worker-1 " + digest[:12],
            tuple(spec["checks"]),
            DraftPlan(
                self.rules["sdlc"],
                base_branch,
                tuple((c["kind"], *c["extra"]) for c in spec["conditions"]),
            ),
        )
        for job in self.rows(
            """SELECT j.*,c.binding,c.authority FROM delivery_job j JOIN claim c USING(ref)
            WHERE c.phase!='cancelled'"""
        ):
            bound = json.loads(job["binding"]) | {"pr": None}
            again = job["attention"] and job["turn"] != turn
            if (
                bound == asdict(snapshot)
                and json.loads(job["authority"]).get("work") == work
                and json.loads(job["spec"]) == spec
                and not again
            ):
                return f"Already assigned as {job['ref']}."
        self.make_room(snapshot, principal, turn, ref)
        # The job comes first: a claim without one could be neither resumed nor withdrawn.
        with write(self.host.path) as db:
            db.execute(
                "INSERT OR REPLACE INTO delivery_job(ref,turn,spec) VALUES(?,?,?)",
                (ref, turn, json.dumps(spec)),
            )
            if "lessons" in request:
                db.execute(
                    "INSERT OR IGNORE INTO reconsideration(ref,lessons) VALUES(?,?)",
                    (ref, json.dumps(reconsider.handoff(request["lessons"]))),
                )
        verdict = self.host.claim(grant, snapshot)
        require(verdict in ("claimed", "resume"), f"claim refused: {verdict}")
        return f"Assigned {ref}. Its checks run next, then the draft is opened."

    def specification(self, request, rules, found, checkout):
        def lines(values, name):
            require(
                isinstance(values, list)
                and all(
                    isinstance(v, str) and v.strip() and not re.search(r"[\r\n]", v)
                    for v in values
                ),
                f"{name} must be single lines",
            )
            return values

        conditions = []
        for item in request["conditions"]:
            lines([item["text"]], "conditions")
            extra = item.get("extra", [])
            require(item["kind"] in KINDS, f"the worker cannot prove a {item['kind']}")
            require(
                set(extra) <= EXTRA, "the worker cannot produce that extra evidence"
            )
            conditions.append(
                {"text": item["text"], "kind": item["kind"], "extra": extra}
            )
        head = found["head"]

        def exists(path):
            entry = run("git", "ls-tree", head, "--", path, cwd=checkout, timeout=20)
            return entry.startswith("100")

        checks = check_runner.plan(rules, request["tests"], exists)
        names = {c["text"] for c in conditions}
        required = visual_checks.plan(
            request.get("work"), rules, str(checkout), found["base"], head
        )
        conditions.extend(required["conditions"])
        checks.update(required["checks"])
        require(
            conditions and len({c["text"] for c in conditions}) == len(conditions),
            "list each condition once",
        )
        for entry in checks.values():
            for proof in entry.get("proofs", []):
                require(
                    proof["condition"] in names, "a proof names no agreed condition"
                )
        draft = {k: request["draft"][k] for k in ("title", "description", "parts")}
        lines([draft["title"]], "the title")
        require(
            isinstance(draft["description"], str) and draft["description"].strip(),
            "fill the description",
        )
        require(draft["parts"], "write the guide")
        for part in draft["parts"]:
            lines([part[k] for k in ("title", "text", "check")], "guide parts")
            require(
                part["files"] and set(part["files"]) <= set(found["paths"]),
                "a guide part names a file this change does not touch",
            )
        spec = {
            "conditions": conditions,
            "exclusions": lines(request.get("exclusions", []), "exclusions"),
            "checks": checks,
            "install": rules.get("install"),
            "draft": draft,
        }
        visual_checks.validate(required, spec)
        return spec

    def make_room(self, snapshot, principal, turn, ref):
        """One author may correct an unpublished assignment. A withdrawn one needs new words."""
        for job in self.rows(
            """SELECT j.*,c.authority,c.phase,c.binding FROM delivery_job j JOIN claim c USING(ref)"""
        ):
            old = json.loads(job["binding"])
            here = old["checkout"] == snapshot.checkout
            same = old["repository"] == snapshot.repository and (
                old["branch"] == snapshot.branch or old["head"] == snapshot.head
            )
            if job["withdrawn"]:
                require(
                    not (here or same) or asked(turn) > job["withdrawn_at"],
                    "this work was withdrawn. Ask the person before assigning it again",
                )
                continue
            if not here or job["phase"] == "cancelled":
                continue
            require(
                job["phase"] == "draft"
                and old["branch"] == snapshot.branch
                and json.loads(job["authority"])["principal"] == principal,
                f"{job['ref']} already holds this checkout",
            )
            self.host.cancel(job["ref"])
            self.set(job["ref"], outcome=f"replaced by {ref}")

    # Work

    def runnable(self):
        return self.rows(
            """SELECT j.* FROM delivery_job j JOIN claim c USING(ref)
            WHERE attention IS NULL AND outcome IS NULL AND c.phase!='cancelled'
            AND retry_at<=? ORDER BY j.rowid""",
            time.time(),
        )

    def note(self, text):
        before = self.rows("SELECT note FROM delivery_worker")
        if before and before[0]["note"] == text:
            return
        with write(self.host.path) as db:
            db.execute("DELETE FROM delivery_worker")
            db.execute("INSERT INTO delivery_worker VALUES(?)", (text,))
        if text:
            self.tell("Draft delivery is waiting", text)

    def hold(self, ref, reason):
        self.set(ref, attention=reason, rerun=None)
        self.tell(f"{ref} waits for you", reason)

    def once(self):
        # The lock is held, so a run folder found here belongs to a pass that died.
        for folder in self.state.glob("run.*"):
            shutil.rmtree(folder, ignore_errors=True)
        self.take_requests()
        jobs = self.runnable()
        if jobs:
            if problem := self.ready(self.rules, self.state):
                self.note(problem)
                return
            self.note(None)
            for job in jobs:
                self.attend(job)
                self.take_requests()
        self.reconsider_drafts()

    def reconsider_drafts(self):
        """Finish delivery first. A lost comparison is never a reason to repeat a review."""
        for item in self.rows(
            """SELECT a.*, r.result AS review FROM reconsideration a
            JOIN independent_review r USING(ref) JOIN delivery_job j USING(ref)
            JOIN claim c USING(ref) WHERE j.outcome IS NOT NULL AND c.phase='pending'
            AND a.result IS NULL"""
        ):
            ref = item["ref"]
            review = json.loads(item["review"])
            binding = review["binding"]
            if item["binding"] is not None:
                advice = ["Comparison interrupted. No recommendation."]
            elif self.rows(
                "UPDATE reconsideration SET binding=? WHERE ref=? AND binding IS NULL RETURNING ref",
                json.dumps(binding),
                ref,
            ):
                try:
                    advice = self.compare_draft(
                        ref, review, json.loads(item["lessons"])
                    )
                except Withdrawn:
                    continue
                except (
                    OSError,
                    subprocess.SubprocessError,
                    ValueError,
                    TypeError,
                    KeyError,
                ):
                    advice = ["Comparison unavailable. No recommendation."]
            else:
                continue
            self.rows(
                """UPDATE reconsideration SET result=? WHERE ref=? AND result IS NULL
                AND EXISTS(SELECT 1 FROM claim WHERE ref=? AND phase='pending')""",
                json.dumps(advice),
                ref,
                ref,
            )

    def compare_draft(self, ref, review, lessons):
        row, grant, current = self.claim(ref)
        packet = self.host.preparation(ref)
        rev = packet["revision"]
        if review["reviewer"] not in ("clear", "findings") or review.get("gaps"):
            return ["Comparison skipped because the independent review is incomplete."]
        if not lessons:
            return ["Comparison skipped because the handoff needs three short lessons."]
        require(
            grant["scope"] == "draft"
            and current.pr
            and grant["plan"]["build"] == self.rules["sdlc"]
            and current.repository in self.rules["repositories"]
            and packet["status"] == "prepared"
            and not packet.get("gaps")
            and all(e["verdict"] == "Supported" for e in packet["evidence"])
            and [e["condition"] for e in packet["evidence"]] == grant["conditions"]
            and review["binding"]
            == review_binding(packet, current.pr, row["reviewer"]),
            "unverified comparison",
        )
        remote = self.github(
            current.checkout, current.repository, current.branch, rev["baseBranch"]
        )

        def fresh():
            back = remote.read(current.pr)
            require(revision(current, rev["baseBranch"]) == rev, "stale comparison")
            active, _, snapshot = self.claim(ref)
            require(
                active == row and snapshot == current and active["phase"] == "pending",
                "assignment changed",
            )
            with write(self.host.path) as db:
                require(
                    self.host._draft_gate(
                        db, ref, current, "request-review", None, back
                    )
                    is None,
                    "draft changed",
                )

        fresh()
        answer = self.compare(current.checkout, packet, review, lessons)
        fresh()
        return reconsider.lines(answer)

    def attend(self, job):
        ref = job["ref"]
        try:
            outcome = self.advance(job)
            self.set(ref, failures=0)
            if outcome:
                self.set(ref, outcome=outcome)
                self.tell(ref, outcome)
        except (
            OSError,
            sqlite3.Error,
            subprocess.SubprocessError,
            json.JSONDecodeError,
        ) as exc:
            failures = job["failures"] + 1
            if failures >= MAX_FAILURES:
                self.hold(ref, f"failed {failures} times. {tail(exc)}")
            else:
                delay = min(3600, 60 * 2**failures)
                self.set(ref, failures=failures, retry_at=time.time() + delay)
        except Withdrawn:
            pass
        except (ValueError, KeyError, TypeError) as exc:
            self.hold(ref, str(exc) or type(exc).__name__)

    def claim(self, ref):
        self.take_requests()
        row = self.rows("SELECT * FROM claim WHERE ref=?", ref)[0]
        if row["phase"] == "cancelled":
            raise Withdrawn
        return row, json.loads(row["authority"]), Snapshot(**json.loads(row["binding"]))

    def confirm(self, ref, spec):
        """Reject withdrawals and stale evidence before relying on a saved check."""
        _, grant, current = self.claim(ref)
        required = visual_checks.plan(
            grant.get("work"),
            self.rules["repositories"].get(current.repository, {}),
            current.checkout,
            current.base,
            current.head,
        )
        visual_checks.validate(required, spec)

    def advance(self, job):
        ref, spec = job["ref"], json.loads(job["spec"])
        _, grant, current = self.claim(ref)
        actor, base_branch = grant["principal"], grant["plan"]["base_branch"]
        require(
            grant["plan"]["build"] == self.rules["sdlc"],
            "the approved sdlc build changed since this was assigned",
        )
        self.settle_checks(job, spec, actor, current, base_branch)
        remote = self.github(
            current.checkout, current.repository, current.branch, base_branch
        )
        folder = self.state / "drafts" / ref
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        # The lock is held, so this half-written handoff belongs to a pass that died.
        (folder / "pr.partial").unlink(missing_ok=True)

        def unless_withdrawn(step, *args):
            self.confirm(ref, spec)
            return step(*args)

        def push(head):
            unless_withdrawn(remote.push, head)

        end = time.time() + PASS_SECONDS
        while time.time() < end:
            claim, _, current = self.claim(ref)
            key, outcome = self.stage(ref)
            if outcome:
                return outcome
            if not key:
                stages.enqueue(
                    self.host, ref, actor, current, spec["draft"], host_allowed=True
                )
                continue
            packet = self.host.preparation(ref)
            if packet and packet["status"] == "prepared" and claim["phase"] == "draft":
                self.offer(remote, packet, folder, current, push)
            following = stages.wake(
                self.host,
                key,
                actor,
                current,
                host_allowed=True,
                readback=lambda number=current.pr: remote.read(number),
                publish=lambda _key, *text: unless_withdrawn(remote.publish, *text),
                directory=folder,
                review=lambda *plan: unless_withdrawn(self.review, *plan),
                invoke=self.invoke,
            )
            if following == key:
                time.sleep(self.pause)
        return None

    def settle_checks(self, job, spec, actor, current, base_branch):
        ref = job["ref"]
        self.confirm(ref, spec)
        approved = self.rules["repositories"].get(current.repository, {})
        if any(check["state"] == "waiting" for check in self.host.checks(ref)):
            # The change is committed. This records the edit and opens every check.
            verdict = self.host.attempt(ref, actor, current, "edit", host_allowed=True)
            require(verdict == "admit", verdict)
        for check in self.host.checks(ref):
            if check["state"] in ("passed", "failed"):
                continue
            self.confirm(ref, spec)
            key = check["id"]
            saved = self.rows("SELECT * FROM delivery_receipt WHERE id=?", key)
            if not saved:
                found = revision(current, base_branch)
                entry = spec["checks"][check["name"]]
                require(
                    entry["rule"] in approved.get("checks", {}).values()
                    and spec["install"] == approved.get("install"),
                    f"“{check['name']}” is no longer an approved check",
                )
                if check["state"] == "running":
                    require(
                        job["rerun"] == key,
                        f"the check “{check['name']}” was interrupted. Retry to run it again",
                    )
                    self.set(ref, rerun=None)
                else:
                    verdict = self.host.attempt(
                        *(ref, actor, current, "test-repair"),
                        host_allowed=True,
                        check=key,
                    )
                    require(verdict == "admit", verdict)
                passed, receipt = self.check(
                    current.checkout,
                    found,
                    entry,
                    spec["install"],
                    key,
                    self.state,
                )
                self.confirm(ref, spec)
                require(
                    not receipt.get("unfinished"),
                    f"the check “{check['name']}” could not run. {receipt['summary']}",
                )
                with write(self.host.path) as db:
                    db.execute(
                        "INSERT INTO delivery_receipt VALUES(?,?,?)",
                        (key, passed, json.dumps(receipt, ensure_ascii=False)),
                    )
                saved = self.rows("SELECT * FROM delivery_receipt WHERE id=?", key)
            verdict = self.host.finish_check(
                *(ref, actor, current, key),
                passed=bool(saved[0]["passed"]),
                receipt=saved[0]["receipt"],
            )
            require(verdict in ("recorded", "already recorded"), verdict)

    def offer(self, remote, packet, folder, current, push):
        """Everything that can be refused happens before the single publication is spent."""
        checked = packet["revision"]
        require(remote.read() is None, "this branch already has a PR")
        file = folder / "offer.md"
        file.write_bytes(packet["body"].encode())
        remote.check_text(packet["draft"]["title"], file)
        # The text check is slow, so the last look at both ends comes after it.
        require(
            revision(current, checked["baseBranch"]) == checked,
            "the branch changed since the checks ran",
        )
        require(
            remote.base() == checked["base"],
            "the parent moved on GitHub since the checks ran",
        )
        try:
            push(checked["head"])
        except subprocess.CalledProcessError as exc:
            raise ValueError("push refused: " + tail(exc)) from exc

    def stage(self, ref):
        """The open stage, or how the chain ended."""
        if not self.rows(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='delivery_stage'"
        ):
            return None, None
        rows = self.rows("SELECT * FROM delivery_stage WHERE ref=?", ref)
        for row in rows:
            require(not row["stopped"], row["stopped"])
            if row["successor"] is None:
                return row["key"], None
        if not rows:
            return None, None
        packet = self.host.preparation(ref)
        if packet["status"] == "blocked":
            missing = [
                f"{e['condition']}: {e['summary']}"
                for e in packet.get("evidence", [])
                if e["verdict"] != "Supported"
            ]
            raise ValueError(
                "not published. " + " ".join([*packet.get("gaps", []), *missing])
            )
        review = json.loads(
            self.rows("SELECT result FROM independent_review WHERE ref=?", ref)[0][
                "result"
            ]
        )
        said = {
            "clear": "The reviewer found nothing.",
            "findings": "The reviewer has findings.",
            "gap": "The review is incomplete.",
        }[review["reviewer"]]
        return None, f"The draft is open. {said}"


def main():
    state = deliver.private(deliver.STATE)
    inbox = deliver.private(deliver.INBOX)
    with (state / "worker.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        Worker(Host.desktop(), approved(), state=state, inbox=inbox).once()
    return 0
