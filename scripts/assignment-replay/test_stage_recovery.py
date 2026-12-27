import json
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "home/agents/scripts"))
import stage_recovery as stages
import test_preparation as prep
from delivery_guard import Host, write


class Recovery(unittest.TestCase):
    def setUp(self):
        self.c = c = prep.Preparation()
        c.setUp()
        self.addCleanup(c.doCleanups)
        c.finish(c.receipt())
        self.ref = "demo"
        self.key = self.queue()
        self.jobs = {}
        self.published = []
        self.reviews = []
        self.back = None
        self.run_fails = False

    def queue(self):
        return stages.enqueue(
            self.c.host,
            self.ref,
            "author",
            self.c.current,
            prep.DRAFT,
            host_allowed=True,
        )

    def invoke(self, op, *args, body=None):
        if op == "run":
            name, _, _, key, _, build = args
            self.assertEqual(build, self.c.build)
            self.jobs.setdefault(key, (len(self.jobs) + 1, name, json.loads(body)))
            run = self.jobs[key][0]
            return {"run": {"id": run, "pipeline": name, "status": "running"}}
        self.assertEqual(op, "show")
        run = int(args[0])
        _, name, request = list(self.jobs.values())[run - 1]
        if name == "sdlc.prepare":
            output = "preparation"
            value = self.c.fake(request) | {"schema": 1, "findings": []}
        else:
            output = "review"
            binding = {
                k: v for k, v in request.items() if k not in ("stage", "reports")
            }
            value = {"binding": binding, "prompt": "review", "reviewer": "gap"}
        data = {
            "plan": {"package": {"hash": self.c.build}},
            "input": request,
            output: value,
        }
        return {
            "run": {
                "id": run,
                "pipeline": name,
                "status": "failed" if self.run_fails else "finished",
                "error": "failure" if self.run_fails else None,
            },
            "artifacts": [
                {"run_id": run, "kind": k, "body": json.dumps(v)}
                for k, v in data.items()
            ],
        }

    def publish(self, key, title, file):
        self.published.append(key)
        packet = self.c.host.preparation(self.ref)
        self.assertEqual(packet["body"], file.read_text())
        self.back = self.c.readback(packet)

    def review(self, checkout, plan):
        self.reviews.append(plan["binding"]["revision"]["head"])
        return {"status": "unavailable", "raw": None}

    def wake(self, key=None, actor="author", **args):
        options = {
            "readback": lambda: self.back,
            "publish": self.publish,
            "invoke": self.invoke,
            "directory": self.c.root,
            "review": self.review,
            "host_allowed": True,
        }
        return stages.wake(
            Host(self.c.host.path),
            key or self.key,
            actor,
            self.c.current,
            **(options | args),
        )

    def stopped(self):
        with write(self.c.host.path) as db:
            return db.execute(
                "SELECT stopped FROM delivery_stage WHERE key=?", (self.key,)
            ).fetchone()[0]

    def prepared(self):
        self.assertEqual(self.wake(), self.key)
        self.assertEqual(self.wake(), self.key)
        self.assertFalse(self.published)

    def plan(self):
        self.prepared()
        plan = self.wake()
        self.c.current = replace(self.c.current, pr=42)
        return plan

    def test_repeat_uses_one_submission_and_one_effect(self):
        self.assertEqual(self.queue(), self.key)
        plan = self.plan()
        self.assertEqual(self.wake(), plan)
        self.assertEqual(self.wake(), plan)
        self.assertEqual(self.wake(plan, review=None), plan)
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(self.wake(plan), plan)
        self.assertFalse(self.reviews)
        collect = self.wake(plan)
        self.assertEqual(self.wake(plan), collect)
        self.assertEqual(self.wake(collect), collect)
        self.assertIsNone(self.wake(collect))
        self.assertIsNone(self.wake(collect))
        self.assertEqual(stages.unfinished(self.c.host), [])
        self.assertEqual(self.reviews, [self.c.head])
        self.assertEqual(self.published, [self.key])
        self.assertEqual(len(self.jobs), 3)

    def test_unknown_effect_never_publishes_again(self):
        self.prepared()

        def lost(*args):
            self.published.append(args[0])
            raise ConnectionError()

        with self.assertRaises(ConnectionError):
            self.wake(publish=lost)
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "ask the owner"):
                self.wake()
        self.assertEqual(self.published, [self.key])

    def test_late_success_cannot_start_review_of_another_head(self):
        c = self.c
        self.wake()
        c.head = c.commit("name.py", "def keep(value): return value or 'new'\n")
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "stale revision"):
                self.wake()
        self.assertEqual(c.host.cancel(self.ref), 1)
        c.current = replace(c.current, head=c.head)
        self.ref = "revision-b"
        self.assertEqual(
            c.host.claim(replace(c.grant, ref=self.ref), c.current), "claimed"
        )

        def act(op, **kw):
            self.assertEqual(
                c.host.attempt(
                    self.ref, "author", c.current, op, host_allowed=True, **kw
                ),
                "admit",
            )

        act("edit")
        c.key = c.host.checks(self.ref)[0]["id"]
        act("test-repair", check=c.key)
        c.host.finish_check(
            self.ref,
            "author",
            c.current,
            c.key,
            passed=True,
            receipt=json.dumps(c.receipt()),
        )
        old = self.key
        self.key = self.queue()
        self.assertNotEqual(old, self.key)
        self.wake()
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "withdrawn"):
                self.wake(old)
        self.assertFalse(self.published or self.reviews)
        self.wake()
        plan = self.wake()
        c.current = replace(c.current, pr=42)
        self.wake(plan)
        self.assertFalse(self.reviews)
        self.wake(plan)
        self.assertEqual(self.reviews, [c.head])

    def test_base_moves_before_late_success(self):
        self.wake()
        self.c.git("update-ref", "refs/remotes/origin/feat/parent", self.c.parent)
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "stale revision"):
                self.wake()
        self.assertFalse(self.published or self.reviews)

    def test_closed_pr_competing_owner_and_withdrawal(self):
        plan = self.plan()
        self.wake(plan)
        rival = replace(self.c.grant, ref="rival", principal="other")
        self.assertEqual(
            self.c.host.claim(rival, replace(self.c.current, pr=None)), "conflict"
        )
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "different owner"):
                self.wake(plan, actor="other")
            with self.assertRaisesRegex(ValueError, "closed or changed"):
                self.wake(plan, readback=lambda: self.back | {"state": "CLOSED"})
        self.c.host.cancel(self.ref)
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "withdrawn"):
                self.wake(plan)
        self.assertFalse(self.reviews)
        self.assertEqual(stages.unfinished(self.c.host), [])

    def test_lost_replies_have_a_budget_and_reuse_the_same_key(self):
        submissions = []

        def drop(*args, body):
            submissions.append(args[4])
            raise TimeoutError()

        for _ in range(stages.MAX_SUBMISSIONS):
            with self.assertRaises(TimeoutError):
                self.wake(invoke=drop)
        self.assertEqual(stages.unfinished(self.c.host), [self.key])
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "saved submission"):
                self.wake(invoke=drop)
        self.assertEqual(submissions, [self.key] * 3)
        self.assertIn("saved submission", self.stopped())
        self.assertEqual(stages.unfinished(self.c.host), [])

    def test_last_reply_can_arrive_after_another_wake_gave_up(self):
        def drop(*args, body):
            raise TimeoutError()

        for _ in range(stages.MAX_SUBMISSIONS - 1):
            with self.assertRaises(TimeoutError):
                self.wake(invoke=drop)

        def slow(*args, body):
            with self.assertRaisesRegex(ValueError, "saved submission"):
                self.wake(invoke=drop)
            return self.invoke(*args, body=body)

        self.assertEqual(self.wake(invoke=slow), self.key)
        self.assertIsNone(self.stopped())
        self.assertEqual(self.wake(), self.key)
        self.assertEqual(self.c.host.preparation(self.ref)["status"], "prepared")

    def test_overlapping_wake_leaves_a_recorded_run_alone(self):
        with write(self.c.host.path) as db:
            before = db.execute(
                "SELECT * FROM delivery_stage WHERE key=?", (self.key,)
            ).fetchone()
        self.wake()
        with self.assertRaisesRegex(ValueError, "saved submission"):
            stages.receipt(self.c.host, before, "author", self.c.current, self.invoke)
        self.assertIsNone(self.stopped())
        self.assertEqual(self.wake(), self.key)

    def test_late_reply_keeps_another_stop(self):
        def slow(*args, body):
            with self.assertRaisesRegex(ValueError, "owner said no"):
                stages.stop(self.c.host, self.key, "owner said no")
            return self.invoke(*args, body=body)

        self.assertEqual(self.wake(invoke=slow), self.key)
        self.assertEqual(self.stopped(), "owner said no")

    def test_review_that_breaks_is_saved_as_failed(self):
        for error in (
            subprocess.TimeoutExpired("codex", 300),
            OSError("no space"),
            ValueError("review checkout changed"),
        ):
            with self.subTest(error=type(error).__name__):
                case = Recovery()
                case.setUp()
                try:
                    plan = case.plan()
                    case.wake(plan)

                    def broken(*args, case=case, error=error):
                        case.reviews.append("started")
                        raise error

                    collect = case.wake(plan, review=broken)
                    self.assertNotEqual(collect, plan)
                    self.assertEqual(case.wake(plan, review=broken), collect)
                    self.assertEqual(case.reviews, ["started"])
                    case.wake(collect)
                    (report,) = [
                        r
                        for r in case.jobs[collect][2]["reports"]
                        if r["producer"] == "codex"
                    ]
                    self.assertEqual(report["status"], "failed")
                    self.assertIn(type(error).__name__, report["reason"])
                    self.assertIsNone(case.wake(collect))
                    self.assertEqual(stages.unfinished(case.c.host), [])
                finally:
                    case.doCleanups()

    def test_failed_and_refused_stages_cannot_publish(self):
        with self.assertRaisesRegex(ValueError, "host refused"):
            self.wake(host_allowed=False)
        self.assertFalse(self.jobs)
        self.wake()
        self.run_fails = True
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "failure"):
                self.wake()
        self.assertFalse(self.published or self.reviews)
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(stages.unfinished(self.c.host), [])

    def test_host_restriction_stops_resume(self):
        self.c.host.only_checks_remain(self.ref)
        with self.assertRaisesRegex(ValueError, "withdrawn"):
            self.wake()
        self.assertFalse(self.jobs or stages.unfinished(self.c.host))

    def test_refusal_is_never_retried(self):
        calls = []

        def refused(*args, body):
            calls.append(args[0])
            raise subprocess.CalledProcessError(2, args)

        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "submission refused"):
                self.wake(invoke=refused)
        self.assertEqual(calls, ["run"])
        self.assertEqual(stages.unfinished(self.c.host), [])

    def test_refused_status_read_is_never_retried(self):
        self.wake()
        calls = []

        def refused(*args):
            calls.append(args[0])
            raise subprocess.CalledProcessError(2, args)

        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "status read refused"):
                self.wake(invoke=refused)
        self.assertEqual(calls, ["show"])
        self.assertIn("status read refused", self.stopped())
        self.assertEqual(stages.unfinished(self.c.host), [])
        self.assertFalse(self.published)

    def test_unreachable_status_read_can_be_retried(self):
        self.wake()

        def unreachable(*args):
            raise subprocess.CalledProcessError(3, args)

        for _ in range(stages.MAX_SUBMISSIONS + 1):
            with self.assertRaises(subprocess.CalledProcessError):
                self.wake(invoke=unreachable)
        self.assertIsNone(self.stopped())
        self.assertEqual(self.wake(), self.key)
        self.assertEqual(self.c.host.preparation(self.ref)["status"], "prepared")

    def test_withdrawal_during_readback_prevents_review(self):
        plan = self.plan()
        self.wake(plan)

        def withdraw(*args):
            result = self.invoke(*args)
            self.c.host.cancel(self.ref)
            return result

        with self.assertRaisesRegex(ValueError, "withdrawn"):
            self.wake(plan, invoke=withdraw)
        self.assertFalse(self.reviews)
