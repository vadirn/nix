import json
import subprocess
import unittest
from dataclasses import replace
from pathlib import Path

import test_bounded_repair as repairs
import test_stage_recovery as fixture
from delivery_guard import Host, write


class Desktop(unittest.TestCase):
    def setUp(self):
        self.runbook = fixture.Recovery()
        self.runbook.setUp()
        self.addCleanup(self.runbook.doCleanups)
        c = self.runbook.c
        self.host = Host.desktop(c.root)
        self.path = self.host.path.with_suffix(".json")
        self.host.path.unlink()
        Path(c.host.path).replace(self.host.path)
        c.host = Host(self.host.path)
        self.assertFalse(self.path.exists())

    def rows(self):
        feed = json.loads(self.path.read_bytes())
        self.assertEqual(feed["form"], 1)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        return feed["drafts"]

    def test_restart_and_replay_with_a_non_coding_neighbor(self):
        r = self.runbook
        plan = r.plan()
        (row,) = self.rows()
        self.assertEqual(row["key"], "demo/app#42")
        self.assertEqual(row["assignment"], "demo")
        self.assertEqual(row["reviewer"], "waiting")
        self.assertEqual(row["base"], r.c.base)
        self.assertEqual(row["parent"], "feat/parent")
        self.assertEqual(row["head"], r.c.head)
        self.assertEqual(row["body"], r.back["body"])
        self.assertEqual(r.wake(plan), plan)
        collect = r.wake(plan)
        self.assertEqual(r.wake(collect), collect)
        self.assertIsNone(r.wake(collect))
        again = self.path.read_bytes()
        self.assertIsNone(r.wake(collect))
        self.assertEqual(again, self.path.read_bytes())
        self.assertEqual(len(r.reviews), 1)
        self.assertEqual(self.rows()[0]["reviewer"], "gap")
        self.path.unlink()
        host = Host.desktop(r.c.root)
        self.assertEqual(again, self.path.read_bytes())
        other = r.c.root / "other"
        other.mkdir()
        grant = replace(r.c.grant, ref="trailer", scope="local", human_turn="unrelated")
        self.assertEqual(
            host.claim(grant, replace(r.c.current, pr=None, checkout=str(other))),
            "claimed",
        )
        self.assertEqual(self.path.read_bytes(), again)
        for item in [
            str(other),
            "trailer",
            "human_turn",
            "authority",
            "checkout",
            "principal",
            "reports",
        ]:
            self.assertNotIn(item, again.decode())

    def test_failure_cancellation_and_rollback(self):
        r = self.runbook
        key = r.plan()
        before = self.path.read_bytes()
        with self.assertRaises(RuntimeError), write(self.host.path) as db:
            db.execute("UPDATE claim SET phase='cancelled'")
            raise RuntimeError("stop")
        self.assertEqual(before, self.path.read_bytes())
        with self.assertRaises(ValueError):
            fixture.stages.stop(self.host, key, "needs a decision")
        self.assertIn("needs a decision", self.rows()[0]["gaps"])
        with write(self.host.path) as db:
            db.execute("UPDATE claim SET phase='cancelled'")
        self.assertEqual(self.rows()[0]["phase"], "cancelled")

    def test_refused_status_read_explains_the_waiting_draft(self):
        r = self.runbook
        key = r.plan()
        self.assertEqual(r.wake(key), key)
        self.assertEqual(self.rows()[0]["gaps"], [])

        def refused(*args):
            raise subprocess.CalledProcessError(2, args)

        with self.assertRaises(ValueError):
            r.wake(key, invoke=refused)
        (row,) = self.rows()
        self.assertEqual(row["reviewer"], "waiting")
        self.assertIn("status read refused", " ".join(row["gaps"]))

    def test_wrong_assignment_cannot_clear_a_draft(self):
        self.runbook.plan()
        with write(self.host.path) as db:
            db.execute(
                "INSERT INTO independent_review VALUES (?,?)",
                (
                    "demo",
                    json.dumps({"reviewer": "clear", "binding": {"pr": 43}, "run": 12}),
                ),
            )
        (row,) = self.rows()
        self.assertEqual(row["reviewer"], "gap")
        self.assertIn("Mismatched review receipt", row["gaps"])

    def test_late_review_cannot_promote_an_earlier_assignment(self):
        self.runbook.plan()
        c = self.runbook.c
        with write(self.host.path) as db:
            db.execute("UPDATE claim SET phase='cancelled'")
            grant = replace(c.grant, ref="second")
            packet = c.host.preparation("demo")
            packet["scope"]["assignment"] = "second"
            db.execute(
                "INSERT INTO claim SELECT 'second',checkout,?,binding,'ready',NULL FROM claim WHERE ref='demo'",
                (fixture.stages.encode(grant),),
            )
            db.execute(
                "INSERT INTO preparation VALUES('second',?)", (json.dumps(packet),)
            )
        before = self.rows()[0]
        self.assertEqual(before["assignment"], "second")
        with write(self.host.path) as db:
            db.execute(
                "INSERT INTO independent_review VALUES('demo',?)",
                (json.dumps({"reviewer": "clear", "binding": {}, "run": 9}),),
            )
        current, history = self.rows()
        self.assertEqual(current, before)
        self.assertEqual(history["phase"], "cancelled")
        self.assertEqual(current["reviewer"], "waiting")

    def test_regular_store_and_unrelated_file_stay_untouched(self):
        other = self.runbook.c.root / "delivery.json"
        other.write_text("unrelated")
        Host(other.with_suffix(".sqlite"))
        self.assertEqual(other.read_text(), "unrelated")
        self.assertFalse(self.path.exists())

    def test_preserve_report_only_plans_and_repair_history(self):
        case = repairs.BoundedRepair()
        case.setUp()
        self.addCleanup(case.doCleanups)
        host = Host.desktop(case.case.root)
        host.path.unlink()
        case.case.host.path.replace(host.path)
        case.case.host = Host(host.path)
        self.path = host.path.with_suffix(".json")

        def with_plans(workflow, request, kind):
            result, run = case.workflow(workflow, request, kind)
            return result | {"plans": request["plans"]}, run

        case.package.side_effect = with_plans
        case.begin(repair=False)
        self.assertIn("test.py", str(self.rows()[0]["issues"]))
        case.begin()
        case.change()
        case.recheck()
        case.finish()
        new, old = self.rows()
        self.assertEqual((new["head"], old["head"]), (case.next.head, case.prior.head))
        self.assertEqual(new["reviewer"], "unreviewed")
        self.assertIn("Still open", new["gaps"])
        self.assertEqual(old["assignment"], new["assignment"])
        self.assertNotEqual(old["body"], new["body"])
