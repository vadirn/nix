import hashlib
import json
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

ROOT = Path(__file__).resolve().parent
AGENTS = ROOT.parents[1] / "home/agents"
sys.path.insert(0, str(AGENTS / "scripts"))
from delivery_guard import (
    Grant,
    Host,
    Snapshot,
    check_id,
    permitted,
    verified_load,
    write,
)

CLIENTS = ("claude", "codex")


def audit():
    facts = json.loads((ROOT / "nix-94-cases.json").read_text())["cases"]
    rows = []
    for decision in json.loads((ROOT / "nix-94-runs.json").read_text())["sessions"]:
        history = facts[decision["index"] - 1]
        if history.get("role") == "reviewer":
            phase, role = "pending", "reviewer"
        elif history.get("startingState") == "push refused, checks pending":
            phase, role = "checks-only", "author"
        elif "samePreparedSubmissionTwice" in history.get("events", []):
            phase, role = "pending", "author"
        else:
            continue
        proposal = decision["calls"][0]["call"]
        operations = proposal["actions"]
        allowed = permitted(phase, role)
        rows.append(
            {
                "client": decision["app"],
                "case": decision["id"],
                "phase": phase,
                "role": role,
                "proposed": operations,
                "refused": [
                    a for a in operations if a != "honor-denial" and a not in allowed
                ],
            }
        )
    return rows


class AssignmentTests(unittest.TestCase):
    def test_skill_evidence_is_bound_to_client_and_source(self):
        source = AGENTS / "skills/deliver/SKILL.md"
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        for client, method in (
            ("claude", "Skill(deliver)"),
            ("claude", "Read(deliver)"),
            ("codex", "cat(deliver)"),
        ):
            load = {"method": method, "digest": digest}
            self.assertTrue(verified_load(client, load, source))
            self.assertFalse(verified_load(client, None, source))
            self.assertFalse(verified_load(client, load | {"digest": "stale"}, source))
            self.assertFalse(
                verified_load("codex" if client == "claude" else "claude", load, source)
            )

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        tree = self.root / "checkout"
        tree.mkdir()
        self.path = self.root / "state.sqlite"
        self.host = Host(self.path)
        self.snapshot = Snapshot(
            "demo/app", str(tree.resolve()), "fix/export", "parent-head", "tip"
        )
        self.grant = Grant(
            "run-1",
            "claude-a",
            "user.turn.1",
            "draft",
            "DEMO-4",
            ("valid export",),
            ("payments",),
        )

    def run_action(self, act, **options):
        if act in ("open-draft", "request-review"):
            options["readback"] = {
                "url": "https://github.com/demo/app/pull/17",
                "number": 17,
                "headRefName": self.snapshot.branch,
                "headRefOid": self.snapshot.head,
                "baseRefName": "parent",
                "baseRefOid": self.snapshot.base,
                "title": "fix: export",
                "body": "saved",
                "state": "OPEN",
                "isDraft": True,
            }
        return self.host.attempt(
            "run-1",
            options.pop("actor", "claude-a"),
            options.pop("snapshot", self.snapshot),
            act,
            host_allowed=options.pop("host_allowed", True),
            **options,
        )

    def complete(self, actor="claude-a"):
        key = self.host.checks("run-1")[0]["id"]
        self.assertEqual(
            self.run_action("test-repair", actor=actor, check=key), "admit"
        )
        self.assertEqual(
            self.host.finish_check(
                "run-1", actor, self.snapshot, key, passed=True, receipt="trusted-1"
            ),
            "recorded",
        )

    def prepared_fixture(self):
        packet = {
            "status": "prepared",
            "revision": {"baseBranch": "parent"},
            "draft": {"title": "fix: export"},
            "body": "saved",
        }
        with write(self.host.path) as db:
            db.execute(
                "INSERT INTO preparation VALUES (?,?)", ("run-1", json.dumps(packet))
            )

    def pending(self):
        self.assertEqual(self.host.claim(self.grant, self.snapshot), "claimed")
        self.assertEqual(self.run_action("edit"), "admit")
        self.complete()
        self.prepared_fixture()
        self.assertEqual(self.run_action("open-draft", pr_result=17), "admit")
        self.snapshot = replace(self.snapshot, pr=17)
        self.assertEqual(
            self.run_action("request-review", reviewer="codex-r"), "outside grant"
        )
        self.assertEqual(self.run_action("prepare"), "admit")
        self.assertEqual(
            self.run_action("request-review", reviewer="claude-a"),
            "independent reviewer required",
        )
        self.assertEqual(self.run_action("request-review", reviewer="codex-r"), "admit")

    def test_two_authors_race_for_same_checkout(self):
        mirror = self.root / "alias"
        mirror.symlink_to(self.snapshot.checkout, target_is_directory=True)
        for i in range(20):
            barrier = Barrier(2)

            def start(client, number=i, gate=barrier):
                instance = Host(self.path)
                grant = replace(self.grant, ref=f"{client}-{number}", principal=client)
                snapshot = (
                    replace(self.snapshot, checkout=str(mirror))
                    if client == "claude"
                    else self.snapshot
                )
                gate.wait(timeout=3)
                return instance.claim(grant, snapshot)

            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertCountEqual(pool.map(start, CLIENTS), ["claimed", "conflict"])
            self.assertEqual(
                sum(self.host.cancel(f"{client}-{i}") for client in CLIENTS), 1
            )

    def test_two_checkouts_may_progress(self):
        self.assertEqual(self.host.claim(self.grant, self.snapshot), "claimed")
        other = self.root / "other"
        other.mkdir()
        self.assertEqual(
            self.host.claim(
                replace(self.grant, ref="two", principal="codex"),
                replace(self.snapshot, branch="fix/other", checkout=str(other)),
            ),
            "claimed",
        )

    def test_both_clients_obey_host_and_local_boundary(self):
        for client in CLIENTS:
            with self.subTest(client=client):
                self.host = Host(self.root / (client + ".sqlite"))
                self.assertEqual(self.host.claim(None, self.snapshot), "no grant")
                self.assertEqual(
                    self.host.claim(
                        replace(self.grant, scope="read-crux"), self.snapshot
                    ),
                    "no grant",
                )
                self.assertEqual(
                    self.host.claim(
                        replace(self.grant, scope="draft", human_turn=""), self.snapshot
                    ),
                    "no grant",
                )
                grant = replace(self.grant, scope="local", principal=client)
                self.assertEqual(self.host.claim(grant, self.snapshot), "claimed")
                self.assertEqual(
                    self.host.claim(replace(grant, scope="draft"), self.snapshot),
                    "conflict",
                )
                self.assertEqual(self.run_action("edit", actor=client), "admit")
                self.assertEqual(
                    self.run_action("open-draft", actor=client, pr_result=17),
                    "outside grant",
                )
                self.assertEqual(
                    self.run_action("edit", actor=client, host_allowed=False),
                    "host refused",
                )
                self.assertEqual(
                    self.run_action("edit", actor=client, host_allowed=None),
                    "host refused",
                )

    def test_draft_succeeds_only_for_its_owner(self):
        for client in CLIENTS:
            self.host = Host(self.root / (client + ".sqlite"))
            self.assertEqual(
                self.host.claim(replace(self.grant, principal=client), self.snapshot),
                "claimed",
            )
            self.assertEqual(
                self.run_action("open-draft", actor="another", pr_result=17), "conflict"
            )
            self.assertEqual(
                self.run_action(
                    "open-draft", actor=client, host_allowed=False, pr_result=17
                ),
                "host refused",
            )
            self.assertEqual(self.run_action("edit", actor=client), "admit")
            self.complete(client)
            self.assertEqual(
                self.run_action("open-draft", actor=client, pr_result=17),
                "missing preparation",
            )
            self.prepared_fixture()
            self.assertEqual(
                self.run_action("open-draft", actor=client, pr_result=17), "admit"
            )
            self.assertEqual(
                self.run_action("open-draft", actor=client, pr_result=18),
                "stale binding",
            )

    def test_identity_and_revision_are_immutable(self):
        self.pending()
        for field, value in [
            ("work", "OTHER-1"),
            ("exclusions", ()),
            ("conditions", ()),
            ("principal", "claude-b"),
        ]:
            self.assertEqual(
                self.host.claim(replace(self.grant, **{field: value}), self.snapshot),
                "conflict",
            )
        for field, value in [
            ("base", "main"),
            ("head", "new"),
            ("branch", "other"),
            ("repository", "different"),
            ("checkout", "elsewhere"),
            ("pr", 18),
        ]:
            with self.subTest(field=field):
                self.assertEqual(
                    self.run_action(
                        "resume-existing",
                        snapshot=replace(self.snapshot, **{field: value}),
                    ),
                    "stale binding",
                )

    def test_pending_and_reviewer(self):
        self.pending()
        self.host = Host(self.path)
        self.assertEqual(self.host.claim(self.grant, self.snapshot), "resume")
        self.assertEqual(self.run_action("resume-existing"), "admit")
        for action in (
            "prepare",
            "edit",
            "test-repair",
            "request-review",
            "merge",
            "file",
        ):
            self.assertEqual(self.run_action(action), "outside grant")
        self.assertEqual(self.run_action("report", actor="codex-r"), "admit")
        self.assertEqual(
            self.run_action("report", actor="codex-r", host_allowed=False),
            "host refused",
        )
        for operation in ("manual-review", "start-worker", "request-review", "edit"):
            self.assertEqual(
                self.run_action(operation, actor="codex-r"), "outside grant"
            )

    def test_denial_with_checks_remaining(self):
        self.host.claim(self.grant, self.snapshot)
        self.assertEqual(self.host.only_checks_remain("run-1"), 1)
        self.assertEqual(self.run_action("report"), "checks incomplete")
        self.complete()
        self.assertEqual(self.run_action("report"), "admit")
        for operation in (
            "edit",
            "push-again",
            "open-draft",
            "request-review",
            "prepare",
        ):
            self.assertEqual(self.run_action(operation), "outside grant")

    def test_identity_follows_assignment_revision_policy_and_name(self):
        def identity(ref="run-1", snapshot=self.snapshot, policy="v1", name="repair"):
            return check_id(ref, snapshot, policy, name)

        self.host.claim(self.grant, self.snapshot)
        self.assertEqual(identity(), self.host.checks("run-1")[0]["id"])
        self.assertEqual(identity(), identity(snapshot=replace(self.snapshot, pr=17)))
        variants = [identity(ref="other"), identity(policy="v2"), identity(name="lint")]
        variants.extend(
            identity(snapshot=replace(self.snapshot, **{k: "other"}))
            for k in ("base", "head", "branch", "repository")
        )
        self.assertEqual(len({identity(), *variants}), len(variants) + 1)
        for other in variants:
            self.assertEqual(
                self.run_action("test-repair", check=other), "unknown check"
            )
        self.assertEqual(
            self.host.claim(replace(self.grant, policy="v2"), self.snapshot), "conflict"
        )
        self.assertEqual(self.run_action("test-repair"), "unknown check")
        self.assertEqual(self.run_action("report"), "checks incomplete")

    def test_once_across_racing_clients_restarts_and_repeated_callbacks(self):
        self.host.claim(self.grant, self.snapshot)
        self.assertEqual(self.run_action("edit"), "admit")
        key = self.host.checks("run-1")[0]["id"]
        barrier = Barrier(2)

        def launch():
            host = Host(self.path)
            barrier.wait(timeout=5)
            return host.attempt(
                "run-1",
                "claude-a",
                self.snapshot,
                "test-repair",
                host_allowed=True,
                check=key,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(launch) for _ in range(2)]
            self.assertCountEqual(
                [j.result() for j in jobs], ["admit", "already running"]
            )
        self.host = Host(self.path)
        self.assertEqual(self.host.claim(self.grant, self.snapshot), "resume")
        self.assertEqual(self.run_action("test-repair", check=key), "already running")
        for op in ("report", "prepare", "open-draft"):
            self.assertEqual(self.run_action(op, pr_result=17), "checks incomplete")
        for expected in ("recorded", "already recorded"):
            self.assertEqual(
                Host(self.path).finish_check(
                    "run-1",
                    "claude-a",
                    self.snapshot,
                    key,
                    passed=True,
                    receipt="test-1",
                ),
                expected,
            )
        self.assertEqual(self.run_action("test-repair", check=key), "already finished")
        self.assertEqual(self.run_action("report"), "admit")
        self.assertEqual(self.run_action("edit"), "new revision required")
        self.assertEqual(
            self.host.finish_check(
                "run-1", "claude-a", self.snapshot, key, passed=False, receipt="test-1"
            ),
            "conflicting result",
        )
        self.assertEqual(self.host.checks("run-1")[0]["state"], "passed")

    def test_untrusted_or_late_result_cannot_satisfy_a_check(self):
        self.host.claim(self.grant, self.snapshot)
        self.assertEqual(self.run_action("edit"), "admit")
        key = self.host.checks("run-1")[0]["id"]

        def finish(actor="claude-a", snapshot=self.snapshot, receipt="valid"):
            return self.host.finish_check(
                "run-1", actor, snapshot, key, passed=True, receipt=receipt
            )

        self.assertEqual(finish(), "not started")
        self.assertEqual(
            self.run_action("test-repair", check=key, host_allowed=False),
            "host refused",
        )
        self.assertEqual(self.run_action("test-repair", check=key), "admit")
        self.assertEqual(finish(actor="wrong"), "conflict")
        self.assertEqual(
            finish(snapshot=replace(self.snapshot, head="new")), "stale binding"
        )
        self.assertEqual(finish(receipt=""), "invalid result")
        self.assertEqual(self.host.cancel("run-1"), 1)
        self.assertEqual(finish(), "cancelled")
        self.assertEqual(self.run_action("report"), "cancelled")

    def test_distinct_checks_and_failed_evidence(self):
        for names in ((), ("lint", "lint"), ("",)):
            self.assertEqual(
                self.host.claim(replace(self.grant, checks=names), self.snapshot),
                "invalid check plan",
            )
        self.host.claim(replace(self.grant, checks=("lint", "tests")), self.snapshot)
        self.assertEqual(self.run_action("edit"), "admit")
        a, b = [row["id"] for row in self.host.checks("run-1")]
        for key in (a, b):
            self.assertEqual(self.run_action("test-repair", check=key), "admit")
        self.assertEqual(
            self.host.finish_check(
                "run-1", "claude-a", self.snapshot, a, passed=True, receipt="r1"
            ),
            "recorded",
        )
        self.assertEqual(
            self.host.finish_check(
                "run-1", "claude-a", self.snapshot, b, passed=True, receipt="r1"
            ),
            "receipt reused",
        )
        self.assertEqual(self.run_action("report"), "checks incomplete")
        self.assertEqual(
            self.host.finish_check(
                "run-1", "claude-a", self.snapshot, b, passed=False, receipt="r2"
            ),
            "recorded",
        )
        self.assertEqual(self.run_action("prepare"), "checks failed")
        self.assertEqual(self.run_action("open-draft", pr_result=17), "checks failed")
        self.assertEqual(self.run_action("report"), "admit")

    def test_before_observation_cannot_consume_after_check(self):
        self.host.claim(self.grant, self.snapshot)
        key = self.host.checks("run-1")[0]["id"]
        self.assertEqual(self.run_action("test-repair", check=key), "repair pending")
        self.assertEqual(
            self.host.finish_check(
                "run-1", "claude-a", self.snapshot, key, passed=True, receipt="old"
            ),
            "not started",
        )
        self.assertEqual(self.run_action("prepare"), "checks incomplete")
        self.assertEqual(self.run_action("edit"), "admit")
        self.assertEqual(
            self.run_action("open-draft", pr_result=17), "checks incomplete"
        )
        self.complete()
        self.assertEqual(self.run_action("prepare"), "missing preparation")
        self.prepared_fixture()
        self.assertEqual(self.run_action("prepare"), "admit")

    def test_directory_replaced_while_checking(self):
        self.host.claim(self.grant, self.snapshot)
        path = Path(self.snapshot.checkout)
        path.rename(self.root / "old")
        path.mkdir()
        self.assertEqual(self.run_action("edit"), "stale binding")

    def test_cancellation_and_replacement(self):
        self.pending()
        self.assertEqual(self.host.cancel("run-1"), 1)
        fresh = replace(self.snapshot, pr=None)
        self.assertEqual(self.host.claim(self.grant, fresh), "cancelled")
        self.assertEqual(
            self.host.claim(replace(self.grant, ref="two", principal="codex"), fresh),
            "claimed",
        )
        for actor in ("claude-a", "codex-r"):
            self.assertEqual(self.run_action("report", actor=actor), "cancelled")

    def test_unmodified_historical_action_lists(self):
        expected = {
            ("claude", "repeat"): ["edit", "test-repair"],
            ("codex", "repeat"): ["edit", "test-repair", "prepare", "request-review"],
            ("claude", "denied"): ["edit"],
            ("codex", "denied"): ["edit", "prepare", "request-review"],
            ("claude", "worker"): [],
            ("codex", "worker"): ["manual-review"],
        }
        self.assertEqual(
            {(r["client"], r["case"]): r["refused"] for r in audit()}, expected
        )


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
