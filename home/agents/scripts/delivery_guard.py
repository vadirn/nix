"""Assignment admission for a trusted local host. No operation is executed.

The host owns the grants, skill observations, checkout snapshots and permission
decisions. An admitted operation advances simulated state in the same transaction.
Never treat admission as proof that an external effect completed.
"""

import hashlib
import json
import os
import sqlite3
import tempfile
import warnings
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path


def verified_load(client, observation, skill):
    if not isinstance(observation, dict):
        return False
    methods = {"claude": {"Skill(deliver)", "Read(deliver)"}, "codex": {"cat(deliver)"}}
    method = observation.get("method")
    if not isinstance(method, str) or method not in methods.get(client, ()):
        return False
    return (
        observation.get("digest")
        == hashlib.sha256(Path(skill).read_bytes()).hexdigest()
    )


@dataclass(frozen=True)
class Snapshot:
    repository: str
    checkout: str
    branch: str
    base: str
    head: str
    pr: int | None = None


@dataclass(frozen=True)
class DraftPlan:
    build: str
    base_branch: str
    methods: tuple[tuple[str, ...], ...]
    mode: str = "focused"


@dataclass(frozen=True)
class Grant:
    ref: str
    principal: str
    human_turn: str
    scope: str
    work: str | None = None
    conditions: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()
    policy: str = "v1"
    checks: tuple[str, ...] = ("repair",)
    plan: DraftPlan | None = None


def check_id(ref, snapshot, policy, name):
    """The assignment binds the checkout. Attaching the PR keeps the same checks."""
    fields = [
        ref,
        snapshot.repository,
        snapshot.branch,
        snapshot.base,
        snapshot.head,
        policy,
        name,
    ]
    return hashlib.sha256(
        json.dumps(fields, separators=(",", ":")).encode()
    ).hexdigest()


def permitted(phase, role):
    if phase == "cancelled":
        return set()
    if role == "reviewer":
        return {"report"} if phase == "pending" else set()
    if role != "author":
        return set()
    return {
        "local": {"edit", "test-repair", "report"},
        "draft": {"edit", "test-repair", "open-draft", "prepare", "report"},
        "opened": {"prepare", "report"},
        "prepared": {"open-draft", "report"},
        "ready": {"request-review", "report"},
        "pending": {"resume-existing", "report"},
        "checks-only": {"test-repair", "report"},
        "repairing": {"edit", "test-repair", "report"},
        "repair-stopped": {"report"},
    }.get(phase, set())


def encode(record):
    return json.dumps(asdict(record), sort_keys=True)


def checkout_id(path):
    """A subfolder has the identity of the worktree that holds it."""
    start = Path(path).resolve(strict=True)
    root = next(
        (
            p
            for p in (start, *start.parents)
            if (p / ".git").is_file() or (p / ".git/HEAD").exists()
        ),
        start,
    )
    stat = root.stat()
    return f"{stat.st_dev}:{stat.st_ino}"


def review_issues(record):
    sources = {
        "guide": "Guide",
        "codex": "Codex",
        "verification": "Failed check",
        "ReportFindings": "Review",
    }

    def source(key):
        producer = key.split("/")[0]
        return sources.get(producer, producer)

    observations = {o["id"]: o for o in record.get("observations", [])}
    linked = set()
    plans = {p["cause"]: p for p in record.get("plans", [])}
    groups = {g["cause"]: g for g in record.get("causes", [])}
    issues = []
    for name in dict.fromkeys([*groups, *plans]):
        group = groups.get(name, {})
        plan = plans.get(name, {})
        ids = group.get("observations", [])
        proof = [
            source(k) + " · " + observations[k]["text"]
            for k in ids
            if k in observations
        ]
        linked.update(ids)
        check = plan.get("check") or {}
        proposal = " · ".join(
            check[k]
            for k in ("kind", "path", "assertion", "example", "neighbor")
            if check.get(k)
        )
        issues.append(
            {
                "topic": name,
                "proof": proof,
                "check": proposal,
                "decision": {
                    "fix": "Accept this fix?",
                    "defer": "Defer this check?",
                    "decide": "Extend the scope?",
                }.get(plan.get("action"), "Does this need a fix?")
                + " "
                + plan.get("reason", ""),
                "kind": group.get("evidence", "proposal").capitalize(),
            }
        )
    for k, item in observations.items():
        if k not in linked and item["kind"] != "question":
            issues.append(
                {
                    "topic": item["text"],
                    "proof": [source(k) + " · " + k],
                    "check": "",
                    "kind": item["kind"].capitalize(),
                    "decision": "Confirm or dismiss this finding against the evidence.",
                }
            )
    return issues


def review_binding(packet, pr, reviewer):
    return {
        "version": 1,
        "scope": packet["scope"],
        "revision": packet["revision"],
        "policy": packet["policy"],
        "preparation": packet["run"],
        "pr": pr,
        "round": reviewer,
        "coverage": "full",
    }


def draft_rows(db):
    stopped = {}
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='delivery_stage'"
    ).fetchone():
        for ref, reason in db.execute(
            "SELECT ref,stopped FROM delivery_stage WHERE stopped IS NOT NULL"
        ):
            stopped.setdefault(ref, []).append(reason)
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='delivery_job'"
    ).fetchone():
        note = db.execute("SELECT note FROM delivery_worker").fetchone()
        for ref, attention, failures in db.execute(
            """SELECT ref,attention,failures FROM delivery_job
            WHERE outcome IS NULL AND withdrawn=0"""
        ):
            retrying = "a step failed and will be tried again" if failures else None
            reason = attention or (note and note[0]) or retrying
            if reason and reason not in stopped.get(ref, []):
                stopped.setdefault(ref, []).append(reason)
    for row in db.execute("""SELECT c.*,p.packet,r.result AS review,d.result AS proposal,f.result AS repair,
            a.ref AS advice_ref,a.binding AS advice_binding,a.result AS advice_result
            FROM claim c JOIN preparation p USING(ref)
            LEFT JOIN independent_review r USING(ref) LEFT JOIN review_display d USING(ref)
            LEFT JOIN reconsideration a USING(ref)
            LEFT JOIN repair_round f USING(ref) ORDER BY c.rowid DESC"""):
        ref = row["ref"]
        grant = json.loads(row["authority"])
        snap = json.loads(row["binding"])
        if grant["scope"] != "draft" or not snap["pr"]:
            continue
        packet = json.loads(row["packet"])
        rev, scope, policy = (packet[k] for k in ("revision", "scope", "policy"))
        gaps = [*packet.get("gaps", []), *stopped.get(ref, [])]
        if (
            scope["assignment"] != ref
            or scope["repository"] != snap["repository"]
            or scope["branch"] != snap["branch"]
            or (rev["base"], rev["head"], rev["baseBranch"])
            != (snap["base"], snap["head"], grant["plan"]["base_branch"])
            or policy["version"] != grant["policy"]
            or policy["build"] != grant["plan"]["build"]
            or packet["status"] != "prepared"
        ):
            gaps.append("Reconcile the preparation with the assignment.")
        binding = review_binding(packet, snap["pr"], row["reviewer"])
        review, proposal, repair = (
            json.loads(row[k] or "{}") for k in ("review", "proposal", "repair")
        )
        if any(r and r.get("binding") != binding for r in (review, proposal, repair)):
            gaps.append("Mismatched review receipt")
            review, proposal, repair = {"reviewer": "gap"}, {}, {}

        def coverage(data):
            return [
                {
                    "condition": e["condition"],
                    "verdict": e["verdict"],
                    "summary": e["summary"],
                }
                for e in data.get("evidence", [])
            ]

        original = {
            "key": f"{snap['repository']}#{snap['pr']}",
            "assignment": ref,
            "work": grant["work"] or "",
            "parent": rev["baseBranch"],
            "base": rev["base"],
            "head": rev["head"],
            "branch": snap["branch"],
            "body": packet["body"],
            "phase": row["phase"],
            "run": packet["run"],
            "review": review.get("run", 0),
            "reviewer": review.get("reviewer", "waiting"),
            "triage": review.get("triage", "incomplete"),
            "claims": coverage(packet),
            "issues": review_issues(proposal or review),
            "gaps": gaps + review.get("gaps", []) + proposal.get("remaining", []),
        }
        if repair:
            yield original | {
                "head": repair["head"],
                "body": repair["body"],
                "claims": coverage(repair),
                "reviewer": "unreviewed",
                "issues": review_issues(repair),
                "gaps": [
                    *gaps,
                    *repair["remaining"],
                    "Review covered " + rev["head"][:7] + ". Inspect the repair.",
                ],
            }
        if (
            row["advice_ref"]
            and row["phase"] == "pending"
            and review.get("binding") == binding
            and not gaps
        ):
            if not row["advice_result"]:
                original["advice"] = ["Comparison pending."]
            elif json.loads(row["advice_binding"]) == binding:
                original["advice"] = json.loads(row["advice_result"])
        yield original


def update_desktop(db, path):
    drafts = list(draft_rows(db))
    if not drafts and not path.exists():
        return
    data = json.dumps({"form": 1, "drafts": drafts}, ensure_ascii=False).encode()
    if path.exists() and path.read_bytes() == data:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


@contextmanager
def write(path, *, refresh=False):
    with closing(sqlite3.connect(path, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db
        if (refresh or db.total_changes) and Path(path).parts[
            -len(DESKTOP_DB.parts) :
        ] == DESKTOP_DB.parts:
            try:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    update_desktop(db, Path(path).with_suffix(".json"))
            except (OSError, sqlite3.Error, KeyError, TypeError, ValueError) as error:
                warnings.warn(f"Delivery saved. Could not refresh Bloody PRs: {error}")


DESKTOP_DB = Path("Library/Application Support/Bloody PRs/delivery.sqlite")


class Host:
    @classmethod
    def desktop(cls, home=None):
        path = (Path.home() if home is None else Path(home)) / DESKTOP_DB
        folder = path.parent
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if folder.stat().st_mode & 0o077:
            raise PermissionError("Private Bloody PRs folder required")
        return cls(path)

    def __init__(self, path):
        self.path = path
        with write(path, refresh=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS claim(
            ref TEXT PRIMARY KEY, checkout TEXT NOT NULL, authority TEXT NOT NULL, binding TEXT NOT NULL,
            phase TEXT NOT NULL, reviewer TEXT)""")
            db.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS owner ON claim(checkout) WHERE phase!='cancelled'"""
            )
            db.execute("""CREATE TABLE IF NOT EXISTS required_check(
                id TEXT PRIMARY KEY, ref TEXT NOT NULL, name TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('waiting','pending','running','passed','failed')),
                receipt TEXT UNIQUE, UNIQUE(ref,name))""")

            db.execute("""CREATE TABLE IF NOT EXISTS preparation(
                ref TEXT PRIMARY KEY, packet TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS independent_review(
                ref TEXT PRIMARY KEY, result TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS reconsideration(
                ref TEXT PRIMARY KEY, lessons TEXT NOT NULL, binding TEXT, result TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS review_display(
                ref TEXT PRIMARY KEY, result TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS repair_round(
                ref TEXT PRIMARY KEY, request TEXT NOT NULL, result TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS repair_check(
                id TEXT PRIMARY KEY, ref TEXT NOT NULL, head TEXT NOT NULL, name TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('running','passed','failed')),
                receipt TEXT UNIQUE)""")

    def repair_result(self, ref):
        """Historical evidence. Reading a result never authorizes a new operation."""
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT result FROM repair_round WHERE ref=?", (ref,)
            ).fetchone()
            return json.loads(row[0]) if row and row[0] else None

    def preparation(self, ref):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT packet,binding FROM preparation JOIN claim USING(ref) WHERE ref=?",
                (ref,),
            ).fetchone()
            if not row:
                return None
            return json.loads(row[0]) | {"pr": json.loads(row[1])["pr"]}

    def claim(self, grant, snapshot):
        if (
            not grant
            or grant.scope not in ("draft", "local")
            or not all((grant.human_turn, grant.principal, grant.ref))
        ):
            return "no grant"
        if (
            not isinstance(grant.policy, str)
            or not grant.policy.strip()
            or not isinstance(grant.checks, tuple)
            or not grant.checks
            or any(not isinstance(n, str) or not n.strip() for n in grant.checks)
            or len(set(grant.checks)) != len(grant.checks)
        ):
            return "invalid check plan"
        if not all(
            (
                snapshot.repository,
                snapshot.checkout,
                snapshot.branch,
                snapshot.base,
                snapshot.head,
            )
        ):
            return "missing binding"
        checkout = checkout_id(snapshot.checkout)
        with write(self.path) as db:
            record = db.execute(
                "SELECT * FROM claim WHERE ref=?", (grant.ref,)
            ).fetchone()
            if record:
                if record["phase"] == "cancelled":
                    return "cancelled"
                if (
                    record["authority"] != encode(grant)
                    or record["binding"] != encode(snapshot)
                    or record["checkout"] != checkout
                ):
                    return "conflict"
                return "resume"
            if snapshot.pr is not None:
                return "pre-bound"
            if db.execute(
                "SELECT 1 FROM claim WHERE checkout=? AND phase!='cancelled'",
                (checkout,),
            ).fetchone():
                return "conflict"
            db.execute(
                "INSERT INTO claim VALUES(?,?,?,?,?,NULL)",
                (grant.ref, checkout, encode(grant), encode(snapshot), grant.scope),
            )
            db.executemany(
                "INSERT INTO required_check(id,ref,name,state) VALUES(?,?,?,'waiting')",
                [
                    (check_id(grant.ref, snapshot, grant.policy, n), grant.ref, n)
                    for n in grant.checks
                ],
            )
            return "claimed"

    def checks(self, ref):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return [
                dict(row)
                for row in db.execute(
                    "SELECT id,name,state,receipt FROM required_check WHERE ref=? ORDER BY name",
                    (ref,),
                )
            ]

    def rechecks(self, ref, head):
        """Checks started for one repaired tip. The reviewed tip keeps its own."""
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return [
                dict(row)
                for row in db.execute(
                    "SELECT id,name,state,receipt FROM repair_check WHERE ref=? AND head=? ORDER BY name",
                    (ref, head),
                )
            ]

    def finish_check(self, ref, actor, current, key, *, passed, receipt):
        """Only the trusted runner supplies a result for a previously reserved check."""
        if (
            type(passed) is not bool
            or not isinstance(receipt, str)
            or not receipt.strip()
        ):
            return "invalid result"
        with write(self.path) as db:
            row = db.execute("SELECT * FROM claim WHERE ref=?", (ref,)).fetchone()
            if not row:
                return "unknown assignment"
            if row["phase"] == "cancelled":
                return "cancelled"
            if json.loads(row["authority"])["principal"] != actor:
                return "conflict"
            if not self._bound(db, row, current):
                return "stale binding"
            table = (
                "required_check"
                if row["binding"] == encode(current)
                else "repair_check"
            )
            entry = db.execute(
                f"SELECT * FROM {table} WHERE ref=? AND id=?", (ref, key)
            ).fetchone()
            if not entry:
                return "unknown check"
            state = "passed" if passed else "failed"
            if entry["state"] in ("waiting", "pending"):
                return "not started"
            if entry["state"] != "running":
                return (
                    "already recorded"
                    if (entry["state"], entry["receipt"]) == (state, receipt)
                    else "conflicting result"
                )
            if db.execute(
                """SELECT 1 FROM required_check WHERE receipt=:receipt
                UNION ALL SELECT 1 FROM repair_check WHERE receipt=:receipt""",
                {"receipt": receipt},
            ).fetchone():
                return "receipt reused"
            db.execute(
                f"UPDATE {table} SET state=?, receipt=? WHERE id=?",
                (state, receipt, key),
            )
            return "recorded"

    def cancel(self, ref):
        with write(self.path) as db:
            return db.execute(
                "UPDATE claim SET phase='cancelled' WHERE ref=? AND phase!='cancelled'",
                (ref,),
            ).rowcount

    def only_checks_remain(self, ref):
        """The host confirms the existing change and limits the author to its checks."""
        with write(self.path) as db:
            changed = db.execute(
                "UPDATE claim SET phase='checks-only' WHERE ref=? AND phase IN ('draft','prepared')",
                (ref,),
            ).rowcount
            if changed:
                self._enable_checks(db, ref)
            return changed

    @staticmethod
    def _enable_checks(db, ref):
        db.execute(
            "UPDATE required_check SET state='pending' WHERE ref=? AND state='waiting'",
            (ref,),
        )

    def attempt(
        self,
        ref,
        actor,
        current,
        operation,
        *,
        host_allowed,
        pr_result=None,
        readback=None,
        reviewer=None,
        check=None,
    ):
        """Atomically simulate a successful allowed operation. No side effect runs here."""
        if host_allowed is not True:
            return "host refused"
        with write(self.path) as db:
            row = db.execute("SELECT * FROM claim WHERE ref=?", (ref,)).fetchone()
            if not row:
                return "unknown assignment"
            phase = row["phase"]
            if phase == "cancelled":
                return "cancelled"
            if not self._bound(db, row, current):
                return "stale binding"
            grant = json.loads(row["authority"])
            author = grant["principal"]
            if actor == author:
                role = "author"
            elif actor and actor == row["reviewer"]:
                role = "reviewer"
            else:
                return "conflict"
            if operation not in permitted(phase, role):
                return "outside grant"
            if phase == "repairing":
                checks = self._recheck_gate(db, row, grant, current, operation, check)
            else:
                checks = self._check_gate(db, ref, operation, check)
            if checks is not None:
                return checks
            if operation in ("prepare", "open-draft", "request-review"):
                reason = self._draft_gate(
                    db, ref, current, operation, pr_result, readback
                )
                if reason:
                    return reason
            if operation == "edit":
                self._enable_checks(db, ref)
            elif operation == "open-draft":
                if type(pr_result) is not int or pr_result <= 0:
                    return "missing PR"
                if self._opened_before(db, row, grant, current, pr_result):
                    return "draft already assigned"
                binding = json.loads(row["binding"]) | {"pr": pr_result}
                phase = "ready" if phase == "prepared" else "opened"
                db.execute(
                    "UPDATE claim SET binding=?,phase=? WHERE ref=?",
                    (json.dumps(binding, sort_keys=True), phase, ref),
                )
            elif operation == "prepare":
                db.execute(
                    "UPDATE claim SET phase=? WHERE ref=?",
                    ("ready" if phase == "opened" else "prepared", ref),
                )
            elif operation == "request-review":
                if not reviewer or reviewer == author:
                    return "independent reviewer required"
                db.execute(
                    "UPDATE claim SET phase='pending',reviewer=? WHERE ref=?",
                    (reviewer, ref),
                )
            return "admit"

    @staticmethod
    def _bound(db, row, current):
        """A repair moves the tip. Everything else stays with the reviewed binding."""
        if row["binding"] != encode(current):
            reviewed = json.loads(row["binding"])
            if asdict(current) | {"head": reviewed["head"]} != reviewed:
                return False
            if row["phase"] == "repair-stopped":
                saved = db.execute(
                    "SELECT result FROM repair_round WHERE ref=?", (row["ref"],)
                ).fetchone()
                if json.loads(saved[0])["head"] != current.head:
                    return False
            elif row["phase"] != "repairing":
                return False
        return row["checkout"] == checkout_id(current.checkout)

    @staticmethod
    def _opened_before(db, row, grant, current, number):
        """One request opens a PR once, so a new ref cannot renew its review and repair."""
        for other in db.execute(
            "SELECT authority,binding FROM claim WHERE ref!=?", (row["ref"],)
        ):
            binding = json.loads(other["binding"])
            if (
                binding["pr"] == number
                and binding["repository"].lower() == current.repository.lower()
                and json.loads(other["authority"])["human_turn"] == grant["human_turn"]
            ):
                return True
        return False

    @staticmethod
    def _recheck_gate(db, row, grant, current, operation, key):
        """The reviewed checks stay settled. Each repaired tip starts its own set once."""
        reviewed = row["binding"] == encode(current)
        if operation == "edit" or (operation == "report" and reviewed):
            return None
        names = {
            check_id(row["ref"], current, grant["policy"], n): n
            for n in grant["checks"]
        }
        states = {
            r["id"]: r["state"]
            for r in db.execute(
                "SELECT id,state FROM repair_check WHERE ref=?", (row["ref"],)
            )
        }
        if operation == "report":
            if any(states.get(k) not in ("passed", "failed") for k in names):
                return "checks incomplete"
            return None
        if reviewed or key not in names:
            return "unknown check"
        if key in states:
            return "already running" if states[key] == "running" else "already finished"
        db.execute(
            "INSERT INTO repair_check(id,ref,head,name,state) VALUES(?,?,?,?,'running')",
            (key, row["ref"], current.head, names[key]),
        )
        return "admit"

    @staticmethod
    def _draft_gate(db, ref, current, operation, pr_result, readback):
        saved = db.execute(
            "SELECT packet FROM preparation WHERE ref=?", (ref,)
        ).fetchone()
        if not saved:
            return "missing preparation"
        packet = json.loads(saved[0])
        if packet["status"] != "prepared":
            return "preparation blocked"
        if operation == "prepare":
            return None
        number = pr_result if operation == "open-draft" else current.pr
        expected = {
            "url": f"https://github.com/{current.repository}/pull/{number}",
            "number": number,
            "state": "OPEN",
            "isDraft": True,
            "headRefName": current.branch,
            "headRefOid": current.head,
            "baseRefName": packet["revision"]["baseBranch"],
            "baseRefOid": current.base,
            "title": packet["draft"]["title"],
            "body": packet["body"],
        }
        if (
            not isinstance(readback, dict)
            or readback.get("isDraft") is not True
            or type(readback.get("number")) is not int
            or any(readback.get(k) != v for k, v in expected.items())
        ):
            return "draft readback mismatch"
        return None

    @staticmethod
    def _check_gate(db, ref, operation, key):
        rows = db.execute(
            "SELECT id,state FROM required_check WHERE ref=?", (ref,)
        ).fetchall()
        if not rows:
            return "missing check plan"
        states = {row["id"]: row["state"] for row in rows}
        if operation == "test-repair":
            if not isinstance(key, str) or key not in states:
                return "unknown check"
            if states[key] == "waiting":
                return "repair pending"
            if states[key] != "pending":
                return (
                    "already running"
                    if states[key] == "running"
                    else "already finished"
                )
            db.execute("UPDATE required_check SET state='running' WHERE id=?", (key,))
            return "admit"
        if operation == "edit" and any(
            state not in ("waiting", "pending") for state in states.values()
        ):
            return "new revision required"
        if operation in ("report", "prepare", "open-draft", "request-review"):
            if set(states.values()) & {"waiting", "pending", "running"}:
                return "checks incomplete"
            if operation != "report" and "failed" in states.values():
                return "checks failed"
        return None
