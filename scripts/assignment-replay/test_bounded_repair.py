import json
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import test_independent_review as fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "home/agents/scripts"))
import bounded_repair as repair
from delivery_guard import Host, check_id


class BoundedRepair(unittest.TestCase):
    def setUp(self):
        self.review = fixture.Review()
        self.review.setUp()
        self.addCleanup(self.review.doCleanups)
        self.case = self.review.case
        self.prior = self.case.current
        self.saved = self.review.run_review()
        self.plans = [{"cause": "name", "action": "fix", "check": {"path": "test.py"}}]
        patcher = patch.object(repair, "run_sdlc", side_effect=self.workflow)
        self.package = patcher.start()
        self.addCleanup(patcher.stop)

    def workflow(self, workflow, request, kind):
        self.assertEqual((workflow, kind), ("sdlc.repair", "repair"))
        self.assertEqual(request["collection"]["reports"], self.saved["reports"])
        result = {"binding": self.saved["binding"], "stage": "stopped", "selected": []}
        if request["mode"] == "reserve":
            result.update(stage="eligible", selected=["name"])
        if request["mode"] == "finish":
            after = request["after"]
            self.assertEqual(
                after["proofs"][0]["blob"], self.case.git("rev-parse", "HEAD:test.py")
            )
            result.update(
                remaining=after["remaining"],
                reviewedHead=self.prior.head,
                head=self.next.head,
                tipReviewed=False,
                draft={
                    "description": "Description",
                    "guide": "<!-- guide: "
                    + self.next.head[:12]
                    + " -->\n## Guide\n\n<!-- part: name.py -->\n### Keep names\n\nCheck empty.\n<!-- /part -->\n<!-- /guide -->",
                    "verification": "## Verification\n<!-- verify: tip "
                    + self.next.head
                    + " -->\n\nLeft open.",
                },
            )
        return result, 4

    def begin(self, **kwargs):
        options = {"host_allowed": True, "plans": self.plans, "repair": True} | kwargs
        return repair.begin(
            self.case.host,
            "demo",
            options.pop("actor", "author"),
            self.prior,
            lambda: self.review.back,
            **options,
        )

    def change(self, extra=False):
        if extra:
            self.case.commit("unrelated.py", "pass\n")
        head = self.case.commit("test.py", "assert True\n")
        self.next = replace(self.prior, head=head)
        self.key = check_id("demo", self.next, self.case.grant.policy, "input")

    def attempt(self, operation, current=None, actor="author", **kwargs):
        return self.case.host.attempt(
            "demo", actor, current or self.next, operation, host_allowed=True, **kwargs
        )

    def settle(self, passed=True, receipt="recheck-1"):
        return self.case.host.finish_check(
            "demo", "author", self.next, self.key, passed=passed, receipt=receipt
        )

    def recheck(self, **kwargs):
        self.assertEqual(self.attempt("test-repair", check=self.key), "admit")
        self.assertEqual(self.settle(**kwargs), "recorded")

    def finish(self, **kwargs):
        options = {
            "host_allowed": True,
            "draft": {},
            "proofs": [{"cause": "name", "runs": []}],
            "remaining": ["Still open"],
        } | kwargs
        return repair.finish(
            self.case.host,
            "demo",
            options.pop("actor", "author"),
            self.next,
            lambda: self.review.back,
            **options,
        )

    def test_report_preserves_budget_and_review_only_role(self):
        with self.assertRaisesRegex(ValueError, "assigned author"):
            self.begin(actor=self.saved["binding"]["round"])
        with self.assertRaisesRegex(ValueError, "refused"):
            self.begin(host_allowed=False)
        with self.assertRaisesRegex(ValueError, "replace reviewer"):
            self.begin(extra=[{"producer": "codex"}])
        self.package.assert_not_called()
        self.assertFalse(self.begin(repair=False)["admitted"])
        self.assertNotEqual(self.case.act("edit"), "admit")
        self.assertEqual(self.case.git("rev-parse", "HEAD"), self.prior.head)
        self.assertTrue(self.begin()["admitted"])

    def test_one_reservation_across_two_callers_and_restart(self):
        barrier = Barrier(2)

        def race(*args):
            barrier.wait(10)
            return self.workflow(*args)

        self.package.side_effect = race

        def attempt():
            try:
                return self.begin()["admitted"]
            except ValueError as exc:
                self.assertIn("exhausted", str(exc))
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(attempt) for _ in range(2)]
            self.assertEqual(sum(f.result() for f in futures), 1)
        self.case.host = Host(self.case.host.path)
        with self.assertRaisesRegex(ValueError, "exhausted"):
            self.begin()
        self.review.launch.assert_called_once()

    def test_only_author_can_finish_and_no_second_review(self):
        self.begin()
        self.change()
        self.recheck()
        with self.assertRaisesRegex(ValueError, "assigned author"):
            self.finish(actor="other")
        with self.assertRaisesRegex(ValueError, "refused"):
            self.finish(host_allowed=False)
        result = self.finish()
        self.assertEqual(result["remaining"], ["Still open"])
        self.assertEqual(result["reviewedHead"], self.prior.head)
        self.assertFalse(result["tipReviewed"])
        self.assertIn(self.next.head, result["body"])
        self.assertEqual(Host(self.case.host.path).repair_result("demo"), result)
        with self.assertRaisesRegex(ValueError, "no available"):
            self.finish()
        with self.assertRaisesRegex(ValueError, "exhausted"):
            self.begin()
        self.assertNotEqual(
            self.case.act(
                "request-review", reviewer="again", readback=self.review.back
            ),
            "admit",
        )
        self.assertNotEqual(self.case.act("prepare"), "admit")
        self.review.launch.assert_called_once()

    def test_new_scope_stops(self):
        self.begin()
        self.change(extra=True)
        with self.assertRaisesRegex(ValueError, "scope"):
            self.finish()
        self.assertIsNone(self.case.host.repair_result("demo"))

    def test_stale_receipt_or_moved_pr_rejected(self):
        self.begin()
        self.change()
        with self.assertRaisesRegex(ValueError, "unfinished recheck"):
            self.finish()
        self.assertEqual(self.attempt("test-repair", check=self.key), "admit")
        with self.assertRaisesRegex(ValueError, "unfinished recheck"):
            self.finish()
        self.assertEqual(self.settle(), "recorded")
        self.review.back["headRefOid"] = self.next.head
        with self.assertRaisesRegex(ValueError, "readback"):
            self.finish()

    def test_withdrawal_while_collecting_drops_late_result(self):
        self.begin()
        self.change()
        self.recheck()

        def withdraw(*args):
            self.case.host.cancel("demo")
            return self.workflow(*args)

        self.package.side_effect = withdraw
        with self.assertRaisesRegex(ValueError, "withdrawn"):
            self.finish()
        self.assertIsNone(self.case.host.repair_result("demo"))

    def test_guard_admits_the_repair_it_reserved(self):
        self.assertEqual(self.attempt("edit", self.prior), "outside grant")
        self.begin()
        self.assertEqual(self.attempt("edit", self.prior), "admit")
        self.assertEqual(self.attempt("report", self.prior), "admit")
        self.change()
        self.assertEqual(self.attempt("edit"), "admit")
        self.assertEqual(self.attempt("edit", actor="other"), "conflict")
        self.assertEqual(
            self.attempt("edit", replace(self.next, branch="other")), "stale binding"
        )
        for operation in ("prepare", "open-draft", "request-review"):
            self.assertEqual(self.attempt(operation), "outside grant")
        self.assertEqual(self.attempt("report"), "checks incomplete")
        old = self.case.key
        self.assertEqual(self.attempt("test-repair", check=old), "unknown check")
        self.assertEqual(
            self.attempt("test-repair", self.prior, check=old), "unknown check"
        )
        self.assertEqual(self.settle(), "unknown check")
        self.assertEqual(self.attempt("test-repair", check=self.key), "admit")
        self.assertEqual(self.attempt("test-repair", check=self.key), "already running")
        self.assertEqual(self.attempt("report"), "checks incomplete")
        reused = self.case.host.checks("demo")[0]["receipt"]
        self.assertEqual(self.settle(receipt=reused), "receipt reused")
        self.assertEqual(self.settle(), "recorded")
        self.assertEqual(self.settle(), "already recorded")
        self.assertEqual(
            self.attempt("test-repair", check=self.key), "already finished"
        )
        self.assertEqual(self.attempt("report"), "admit")
        self.finish()
        for current in (self.prior, self.next):
            self.assertEqual(self.attempt("report", current), "admit")
            self.assertEqual(self.attempt("edit", current), "outside grant")
        self.assertEqual(
            self.attempt("report", replace(self.next, head="f" * 40)), "stale binding"
        )

    def test_recorded_recheck_reaches_the_workflow(self):
        self.begin()
        self.change()
        receipt = {"id": self.key, "status": "failed"}
        self.recheck(passed=False, receipt=json.dumps(receipt))
        self.finish()
        (check,) = self.package.call_args.args[1]["after"]["checks"]
        self.assertEqual(
            check,
            {"id": self.key, "name": "input", "state": "failed", "receipt": receipt},
        )

    def test_repair_body_that_cannot_be_composed_keeps_the_result(self):
        self.begin()
        self.change()
        self.recheck()

        def broken(*args):
            result, run = self.workflow(*args)
            result["draft"]["description"] = "## Guide\n\nMine."
            return result | {"verified": True}, run

        self.package.side_effect = broken
        result = self.finish()
        self.assertEqual(result["body"], "")
        self.assertFalse(result["verified"])
        self.assertIn("Still open", result["remaining"])
        self.assertIn("Ambiguous Guide heading", result["remaining"][-1])
        self.assertEqual(self.case.host.repair_result("demo"), result)

    def test_uncertain_result_cannot_reset_the_limit(self):
        self.begin()
        self.change()
        self.recheck()
        self.package.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.finish()
        self.case.host = Host(self.case.host.path)
        with self.assertRaisesRegex(ValueError, "exhausted"):
            self.finish()
        with self.assertRaisesRegex(ValueError, "exhausted"):
            self.begin()
        self.assertEqual(self.package.call_count, 2)
