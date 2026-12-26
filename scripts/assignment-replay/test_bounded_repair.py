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

    def finish(self, **kwargs):
        options = {
            "host_allowed": True,
            "checks": [{"name": "input", "id": self.key}],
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
        with self.assertRaisesRegex(ValueError, "stale recheck"):
            self.finish(checks=[{"name": "input", "id": self.case.key}])
        self.review.back["headRefOid"] = self.next.head
        with self.assertRaisesRegex(ValueError, "readback"):
            self.finish()

    def test_withdrawal_while_collecting_drops_late_result(self):
        self.begin()
        self.change()

        def withdraw(*args):
            self.case.host.cancel("demo")
            return self.workflow(*args)

        self.package.side_effect = withdraw
        with self.assertRaisesRegex(ValueError, "withdrawn"):
            self.finish()
        self.assertIsNone(self.case.host.repair_result("demo"))

    def test_uncertain_result_cannot_reset_the_limit(self):
        self.begin()
        self.change()
        self.package.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.finish()
        self.case.host = Host(self.case.host.path)
        with self.assertRaisesRegex(ValueError, "exhausted"):
            self.finish()
        with self.assertRaisesRegex(ValueError, "exhausted"):
            self.begin()
        self.assertEqual(self.package.call_count, 2)
