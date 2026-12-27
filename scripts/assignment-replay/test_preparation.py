import json
import os
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "home/agents/scripts"))
import draft_preparation as stage
from delivery_guard import DraftPlan, Grant, Host, Snapshot

# The owner's global hooks would run on every fixture commit.
os.environ["GIT_CONFIG_GLOBAL"] = "/dev/null"

BUILD = "a" * 64
CONDITION = "An empty name keeps the previous value"
DRAFT = {
    "title": "fix: keep the previous name",
    "description": "## 🌱 What does this PR do?\n\nKeep the old name when input is empty.\n\n### Why\n\nEmpty input erased the name.\n\n### How\n\nUse the previous value as a fallback.\n\n### Limits\n\nWhitespace still counts as input.\n\n### Check\n\nClear the name and save.\n\n## 👏 Accompanying gif\n\n![](https://example.org/keep.gif)",
    "parts": [
        {
            "title": "Keep the previous name",
            "text": "An empty value used to clear the field.",
            "files": ["name.py"],
            "check": "What happens with whitespace?",
        }
    ],
}


class Preparation(unittest.TestCase):
    build = BUILD

    def git(self, *args):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.org",
                *args,
            ],
            cwd=self.tree,
            text=True,
        ).strip()

    def commit(self, name, text):
        (self.tree / name).write_text(text)
        self.git("add", name)
        self.git("commit", "-qm", "fix: exercise a local fixture")
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tree = self.root / "checkout"
        self.tree.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", "https://github.com/demo/app.git")
        self.main = self.commit("README", "base")
        self.git("switch", "-qc", "feat/parent")
        self.parent = self.commit("name.py", "def keep(value): return value\n")
        self.git("switch", "-qc", "fix/input")
        self.head = self.commit("name.py", "def keep(value): return value or 'old'\n")
        self.git("switch", "-q", "feat/parent")
        self.base = self.commit("unrelated", "another edit")
        self.git("update-ref", "refs/remotes/origin/feat/parent", self.base)
        self.git("switch", "-q", "fix/input")
        self.current = Snapshot(
            "demo/app", str(self.tree), "fix/input", self.base, self.head
        )
        self.grant = Grant(
            "demo",
            "author",
            "request",
            "draft",
            "APP-1",
            (CONDITION,),
            ("whitespace",),
            "p1",
            ("input",),
            DraftPlan(self.build, "feat/parent", (("fix",),)),
        )
        self.host = Host(self.root / "host.sqlite")
        self.assertEqual(self.host.claim(self.grant, self.current), "claimed")
        self.assertEqual(self.act("edit"), "admit")
        self.key = self.host.checks("demo")[0]["id"]

    def act(self, op, **kw):
        return self.host.attempt(
            "demo", "author", self.current, op, host_allowed=True, **kw
        )

    def receipt(self):
        return {
            "id": self.key,
            "isolated": True,
            "executed": 1,
            "status": "passed",
            "summary": "One case ran.",
            "command": ["python3", "-I", "-B", "test.py"],
            "proof": [
                {
                    "condition": CONDITION,
                    "method": method,
                    "test": "empty",
                    "head": head,
                    "input": "an empty name",
                    "outcome": "supported",
                    "detail": detail,
                }
                for method, head, detail in (
                    ("assertion-red", self.parent, "The old version lost the name."),
                    ("tip", self.head, "The fixed version kept it."),
                )
            ],
        }

    def finish(self, receipt, passed=True):
        self.assertEqual(self.act("test-repair", check=self.key), "admit")
        self.assertEqual(
            self.host.finish_check(
                "demo",
                "author",
                self.current,
                self.key,
                passed=passed,
                receipt=json.dumps(receipt),
            ),
            "recorded",
        )

    def prepare(self, draft=DRAFT):
        return stage.prepare(
            self.host, "demo", "author", self.current, draft, host_allowed=True
        )

    def readback(self, packet):
        return {
            "url": "https://github.com/demo/app/pull/42",
            "number": 42,
            "state": "OPEN",
            "isDraft": True,
            "baseRefName": "feat/parent",
            "baseRefOid": self.base,
            "headRefName": "fix/input",
            "headRefOid": self.head,
            "title": packet["draft"]["title"],
            "body": packet["body"],
        }

    def fake(self, request):
        return {
            **request,
            "status": "prepared",
            "run": 1,
            "draft": {
                **request["draft"],
                "guide": "<!-- guide: "
                + self.head[:12]
                + " -->\n## Guide\n\n<!-- part: name.py -->\n### 1. Keep names\n\nPreserve names.\n<!-- /part -->\n<!-- /guide -->",
                "verification": "## Verification\n<!-- verify: tip "
                + self.head
                + " -->\n\nThe case passed.",
            },
        }

    def test_requires_permission_and_current_checkout(self):
        with patch.object(stage, "run_package") as workflow:
            for actor, allowed in (("other", True), ("author", False)):
                with self.assertRaises(ValueError):
                    stage.prepare(
                        self.host,
                        "demo",
                        actor,
                        self.current,
                        DRAFT,
                        host_allowed=allowed,
                    )
            self.git("update-ref", "refs/remotes/origin/feat/parent", self.parent)
            with self.assertRaisesRegex(ValueError, "stale revision"):
                self.prepare()
            workflow.assert_not_called()

    def test_recheck_after_workflow(self):
        self.finish(self.receipt())

        def moving(request):
            self.git("update-ref", "refs/remotes/origin/feat/parent", self.parent)
            return self.fake(request)

        with (
            patch.object(stage, "run_package", moving),
            self.assertRaisesRegex(ValueError, "stale revision"),
        ):
            self.prepare()
        self.assertIsNone(self.host.preparation("demo"))
        self.assertEqual(self.act("prepare"), "missing preparation")

    def test_withdrawal_during_workflow(self):
        self.finish(self.receipt())

        def withdraw(request):
            self.host.cancel("demo")
            return self.fake(request)

        with (
            patch.object(stage, "run_package", withdraw),
            self.assertRaises(ValueError),
        ):
            self.prepare()
        self.assertIsNone(self.host.preparation("demo"))

    def test_only_current_publication_allows_review(self):
        self.finish(self.receipt())
        with patch.object(stage, "run_package", self.fake):
            result = self.prepare()
        self.assertEqual(result["revision"]["mergeBase"], self.parent)
        self.assertEqual(result["revision"]["paths"], ["name.py"])
        self.assertEqual(self.act("prepare"), "admit")
        back = self.readback(result)
        for k, value in {
            "number": 9,
            "state": "CLOSED",
            "isDraft": False,
            "baseRefOid": self.main,
            "headRefOid": self.parent,
            "baseRefName": "main",
            "body": "stale",
            "title": "other",
        }.items():
            self.assertEqual(
                self.act("open-draft", pr_result=42, readback=back | {k: value}),
                "draft readback mismatch",
            )
        self.assertEqual(self.act("open-draft", pr_result=42, readback=back), "admit")
        self.current = replace(self.current, pr=42)
        self.assertEqual(
            self.act(
                "request-review", reviewer="other", readback=back | {"body": "edited"}
            ),
            "draft readback mismatch",
        )
        self.assertEqual(
            self.act("request-review", reviewer="other", readback=back), "admit"
        )
        self.assertEqual(
            self.act("request-review", reviewer="other", readback=back), "outside grant"
        )

    def test_reuse_saved_packet_and_stage_once(self):
        self.finish(self.receipt())
        with patch.object(stage, "run_package", self.fake):
            packet = self.prepare()
        self.host = Host(self.host.path)
        self.assertEqual(self.host.preparation("demo"), packet)
        with (
            patch.object(stage, "run_package") as work,
            self.assertRaisesRegex(ValueError, "reuse"),
        ):
            self.prepare()
        work.assert_not_called()

        def stage_file(directory):
            return stage.for_publication(
                self.host, "demo", "author", self.current, directory, host_allowed=True
            )

        title, path = stage_file(self.root)
        self.assertEqual(title, DRAFT["title"])
        self.assertEqual(path.read_bytes(), packet["body"].encode())
        with self.assertRaisesRegex(ValueError, "already used"):
            stage_file(self.root)
        fresh = self.root / "fresh"
        fresh.mkdir()
        with self.assertRaisesRegex(ValueError, "outside grant"):
            stage_file(fresh)
        self.assertEqual(list(fresh.iterdir()), [])
        (fresh / "pr.partial").write_text("mine")
        with self.assertRaises(FileExistsError):
            stage_file(fresh)
        self.assertEqual((fresh / "pr.partial").read_text(), "mine")

    def test_failed_write_keeps_the_handoff(self):
        self.finish(self.receipt())
        with patch.object(stage, "run_package", self.fake):
            packet = self.prepare()

        def hand_over(directory):
            return stage.for_publication(
                self.host, "demo", "author", self.current, directory, host_allowed=True
            )

        with self.assertRaises(FileNotFoundError):
            hand_over(self.root / "missing")
        self.assertEqual(hand_over(self.root)[1].read_text(), packet["body"])

    def test_subfolder_belongs_to_the_worktree_that_holds_it(self):
        folder = self.tree / "pkg"
        folder.mkdir()
        rival = replace(self.grant, ref="second", principal="other")
        inside = replace(self.current, checkout=str(folder))
        self.assertEqual(self.host.claim(rival, inside), "conflict")
        (folder / ".git").mkdir()
        self.assertEqual(self.host.claim(rival, inside), "conflict")
        self.host.cancel("demo")
        self.assertEqual(self.host.claim(rival, inside), "claimed")

    def test_hidden_changes_stop_preparation(self):
        self.finish(self.receipt())
        hidden = {
            "working tree": [
                (("config", "status.showUntrackedFiles", "no"), "new.py"),
            ],
            "flags": [
                (("update-index", "--assume-unchanged", "name.py"), "name.py"),
                (("update-index", "--no-assume-unchanged", "name.py"), None),
                (("update-index", "--skip-worktree", "name.py"), "name.py"),
            ],
        }
        with patch.object(stage, "run_package") as workflow:
            for reason, cases in hidden.items():
                for command, changed in cases:
                    self.git(*command)
                    if not changed:
                        continue
                    path = self.tree / changed
                    before = path.read_text() if path.exists() else None
                    path.write_text("hidden = True\n")
                    with self.assertRaisesRegex(ValueError, reason):
                        self.prepare()
                    path.write_text(before) if before else path.unlink()
            workflow.assert_not_called()

    def test_sparse_checkout_can_be_prepared(self):
        self.finish(self.receipt())
        self.git("sparse-checkout", "set", "--no-cone", "/name.py")
        self.assertFalse((self.tree / "README").exists())
        with patch.object(stage, "run_package", self.fake):
            self.assertEqual(self.prepare()["status"], "prepared")

    def test_slow_composer_keeps_the_evidence(self):
        self.finish(self.receipt())
        slow = stage.subprocess.TimeoutExpired("compose", 10)
        with (
            patch.object(stage, "run_package", self.fake),
            patch.object(stage, "compose", side_effect=slow),
        ):
            packet = self.prepare()
        self.assertEqual(packet["status"], "blocked")
        self.assertEqual(self.host.preparation("demo"), packet)

    def test_body_that_cannot_be_composed_keeps_the_evidence(self):
        self.finish(self.receipt())
        broken = DRAFT | {"description": DRAFT["description"] + "\n\n## Guide\n\nMine."}
        for status in ("blocked", "prepared"):
            with patch.object(
                stage,
                "run_package",
                lambda request, status=status: self.fake(request) | {"status": status},
            ):
                packet = self.prepare(broken)
            self.assertEqual(packet["status"], "blocked")
            self.assertIn("Ambiguous Guide heading", " ".join(packet["gaps"]))
            self.assertEqual(self.host.preparation("demo"), packet)
            self.assertEqual(self.act("prepare"), "preparation blocked")
        with patch.object(stage, "run_package", self.fake):
            self.assertEqual(self.prepare()["status"], "prepared")

    def test_one_request_opens_a_draft_once(self):
        def publish(ref, turn, number):
            grant = replace(self.grant, ref=ref, human_turn=turn)
            self.host.cancel("demo")
            self.current = replace(self.current, pr=None)
            self.assertEqual(self.host.claim(grant, self.current), "claimed")

            def act(op, **kw):
                return self.host.attempt(
                    ref, "author", self.current, op, host_allowed=True, **kw
                )

            self.assertEqual(act("edit"), "admit")
            key = self.host.checks(ref)[0]["id"]
            self.assertEqual(act("test-repair", check=key), "admit")
            self.host.finish_check(
                ref,
                "author",
                self.current,
                key,
                passed=True,
                receipt=json.dumps(self.receipt() | {"id": key}),
            )
            with patch.object(stage, "run_package", self.fake):
                packet = stage.prepare(
                    self.host, ref, "author", self.current, DRAFT, host_allowed=True
                )
            back = self.readback(packet) | {
                "number": number,
                "url": f"https://github.com/demo/app/pull/{number}",
            }
            verdict = act("open-draft", pr_result=number, readback=back)
            self.host.cancel(ref)
            return verdict

        self.assertEqual(publish("one", "request", 42), "admit")
        self.assertEqual(publish("two", "request", 42), "draft already assigned")
        self.assertEqual(publish("three", "request", 43), "admit")
        self.assertEqual(publish("four", "later request", 42), "admit")

    def test_blocked_packet_survives_and_never_releases_a_draft(self):
        self.finish(self.receipt())
        with patch.object(
            stage,
            "run_package",
            lambda request: self.fake(request) | {"status": "blocked"},
        ):
            self.prepare()
        self.assertEqual(self.act("prepare"), "preparation blocked")
        self.assertEqual(self.host.preparation("demo")["status"], "blocked")
        with self.assertRaisesRegex(ValueError, "no current preparation"):
            stage.for_publication(
                self.host, "demo", "author", self.current, self.root, host_allowed=True
            )
        self.assertFalse((self.root / "pr.md").exists())

    def test_build_must_match_before_and_after_submission(self):
        request = {"policy": {"build": BUILD}}
        packages = {"packages": [{"name": "sdlc", "hash": BUILD}]}
        result = {
            "run": {"id": 4, "status": "finished", "pipeline": "sdlc.prepare"},
            "artifacts": [
                {
                    "kind": "plan",
                    "run_id": 4,
                    "body": json.dumps({"package": {"hash": "other"}}),
                }
            ],
        }
        with (
            patch.object(stage, "trinket", return_value={"packages": []}) as calls,
            self.assertRaisesRegex(ValueError, "unavailable"),
        ):
            stage.run_package(request)
        self.assertEqual(calls.call_count, 1)
        with (
            patch.object(stage, "trinket", side_effect=[packages, result]),
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            stage.run_package(request)


if __name__ == "__main__":
    unittest.main()
