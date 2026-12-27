import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import test_preparation as fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "home/agents/scripts"))
import independent_review as review


class Review(unittest.TestCase):
    def setUp(self):
        c = self.case = fixture.Preparation()
        c.setUp()
        self.addCleanup(c.doCleanups)
        c.finish(c.receipt())
        with patch.object(
            fixture.stage,
            "run_package",
            lambda request: (
                c.fake(request)
                | {
                    "findings": [
                        {
                            "source": "guide",
                            "kind": "question",
                            "text": "What about whitespace?",
                            "files": ["name.py"],
                        }
                    ]
                }
            ),
        ):
            packet = c.prepare()
        self.back = c.readback(packet)
        self.assertEqual(c.act("prepare"), "admit")
        self.assertEqual(c.act("open-draft", pr_result=42, readback=self.back), "admit")
        c.current = replace(c.current, pr=42)
        package = patch.object(review, "run_sdlc", side_effect=self.workflow)
        self.package = package.start()
        self.addCleanup(package.stop)
        launch = patch.object(
            review,
            "native_review",
            return_value={
                "status": "complete",
                "thread": "t",
                "raw": "[P1] investigate",
                "inspected": ["git diff"],
                "readOnly": True,
            },
        )
        self.launch = launch.start()
        self.addCleanup(launch.stop)

    def workflow(self, workflow, request, output):
        self.assertEqual((workflow, output), ("sdlc.review", "review"))
        binding = {
            k: v for k, v in request.items() if k not in ("stage", "reports", "links")
        }
        if request["stage"] == "plan":
            self.assertNotIn("draft", request)
            self.assertNotIn("checks", request)
            return {"binding": binding, "prompt": "Inspect callers"}, 2
        reports = request["reports"]
        return {
            "binding": binding,
            "reports": reports,
            "reviewer": "findings" if reports[-1]["status"] == "complete" else "gap",
        }, 3

    def run_review(self, actor="author", allowed=True):
        return review.review(
            self.case.host,
            "demo",
            actor,
            self.case.current,
            lambda: self.back,
            host_allowed=allowed,
        )

    def test_once_and_recheck_on_reuse(self):
        result = self.run_review()
        rev = result["binding"]["revision"]
        self.assertEqual(
            (rev["base"], rev["mergeBase"], rev["paths"]),
            (self.case.base, self.case.parent, ["name.py"]),
        )
        self.assertEqual([r["producer"] for r in result["reports"]], ["guide", "codex"])
        self.case.host = fixture.Host(self.case.host.path)
        self.assertEqual(self.run_review(), result)
        self.back["baseRefOid"] = self.case.parent
        with self.assertRaisesRegex(ValueError, "readback"):
            self.run_review()
        self.launch.assert_called_once()
        self.assertEqual(self.package.call_count, 2)

    def test_denials_precede_plan(self):
        for actor, allowed in [("author", False), ("other", True)]:
            with self.assertRaises(ValueError):
                self.run_review(actor, allowed)
        self.back["isDraft"] = False
        with self.assertRaisesRegex(ValueError, "readback"):
            self.run_review()
        self.launch.assert_not_called()
        self.package.assert_not_called()

    def test_cancelled_plan_never_starts(self):
        def cancel(*args):
            self.case.host.cancel("demo")
            return self.workflow(*args)

        self.package.side_effect = cancel
        with self.assertRaisesRegex(ValueError, "withdrawn"):
            self.run_review()
        self.launch.assert_not_called()

    def test_cancelled_during_review_drops_late_result(self):
        self.launch.side_effect = lambda *_: (
            self.case.host.cancel("demo") and {"status": "complete"}
        )
        with self.assertRaisesRegex(ValueError, "withdrawn"):
            self.run_review()
        self.assertEqual(self.package.call_count, 1)

    def test_moving_branch_during_review(self):
        def move(*args):
            self.case.git(
                "update-ref", "refs/remotes/origin/feat/parent", self.case.parent
            )
            return {"status": "complete"}

        self.launch.side_effect = move
        with self.assertRaisesRegex(ValueError, "stale revision"):
            self.run_review()
        self.assertEqual(self.package.call_count, 1)

    def test_draft_changed_during_collection(self):
        def change(workflow, request, output):
            if request["stage"] == "collect":
                self.back["state"] = "CLOSED"
            return self.workflow(workflow, request, output)

        self.package.side_effect = change
        with self.assertRaisesRegex(ValueError, "readback"):
            self.run_review()
        self.back["state"] = "OPEN"
        with self.assertRaisesRegex(ValueError, "reconcile"):
            self.run_review()
        self.launch.assert_called_once()

    def test_other_caller_cannot_relaunch(self):
        def busy(*args):
            with self.assertRaisesRegex(ValueError, "reconcile"):
                self.run_review()
            raise subprocess.TimeoutExpired("codex", 300)

        self.launch.side_effect = busy
        result = self.run_review()
        self.assertEqual(result["reviewer"], "gap")
        self.assertEqual(result["reports"][-1]["status"], "failed")
        self.assertEqual(self.run_review(), result)
        self.launch.assert_called_once()

    def test_plan_substitution_stops_launch(self):
        self.package.side_effect = None
        self.package.return_value = ({"binding": {}, "prompt": "anything"}, 2)
        with self.assertRaisesRegex(ValueError, "wrong review plan"):
            self.run_review()
        self.launch.assert_not_called()


class NativeReceipt(unittest.TestCase):
    def test_git_launcher_diagnostics_preserve_the_whole_diff(self):
        diff = "diff --git a/a b/a\n+line with a trailing space "
        warnings = (
            "2026-12-26 09:40:06.837 xcodebuild[42797:3305799]  DVTFilePathFSEvents: Failed to start fs event stream.\n"
            "git: warning: confstr() failed with code 5: couldn't get path of DARWIN_USER_TEMP_DIR\n"
            "git: error: couldn't create cache file '/tmp/xcrun_db-PBHzQ58r' (errno=Operation not permitted)\n"
        )
        self.assertEqual(review.git_output(warnings + diff + "\n"), diff)
        for other in (
            "diff --git a/b b/b\n" + diff,
            diff.splitlines()[0],
            diff.rstrip(),
            diff + "\n+extra",
            "unrecognized\n" + diff,
        ):
            self.assertNotEqual(review.git_output(warnings + other), diff)

    def test_no_binary_is_a_gap(self):
        with patch.object(review.shutil, "which", return_value=None):
            result = review.native_review(
                ".", {"binding": {"revision": {"base": "a", "head": "b"}}}
            )
        self.assertEqual(result["status"], "unavailable")

    def test_full_diff_thread_and_completed_turn_are_required(self):
        def command(cmd, value):
            return {
                "type": "item.completed",
                "item": {
                    "type": "command_execution",
                    "exit_code": 0,
                    "command": cmd,
                    "aggregated_output": value,
                },
            }

        events = [
            {"type": "thread.started", "thread_id": "t"},
            command("git rev-parse HEAD", "abc\n"),
            command("git diff a b", "all\n"),
            {"type": "turn.completed"},
        ]
        expected = review.reviewed_output(events, "raw", "all", "abc")
        self.assertEqual(expected["thread"], "t")
        for i in range(len(events)):
            with self.assertRaises(ValueError):
                review.reviewed_output(
                    events[:i] + events[i + 1 :], "raw", "all", "abc"
                )
        for args in [
            ("", "all", "abc"),
            ("raw", "part", "abc"),
            ("raw", "all", "other"),
        ]:
            with self.assertRaises(ValueError):
                review.reviewed_output(events, *args)


if __name__ == "__main__":
    unittest.main()
