"""Each refusal of the deliver host, reached on its own and named by its reason."""

import json
import os
import sys
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

import test_bounded_repair as repairs
import test_independent_review as reviews
import test_preparation as fixture
from delivery_guard import permitted, write

stage = fixture.stage
review = reviews.review
repair = repairs.repair


class Refusals(unittest.TestCase):
    @contextmanager
    def refuses(self, reason):
        with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
            yield


class Prepared(Refusals):
    def setUp(self):
        self.c = fixture.Preparation()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)

    def sql(self, statement, *values):
        with write(self.c.host.path) as db:
            db.execute(statement, values)


class Assignment(Prepared):
    def test_only_known_roles_hold_operations(self):
        self.assertEqual(permitted("draft", "stranger"), set())
        for role in ("author", "reviewer"):
            self.assertEqual(permitted("cancelled", role), set())

    def test_claim_needs_a_whole_unpublished_binding(self):
        c = self.c
        grant = replace(c.grant, ref="second")
        for field in ("repository", "checkout", "branch", "base", "head"):
            self.assertEqual(
                c.host.claim(grant, replace(c.current, **{field: ""})),
                "missing binding",
            )
        self.assertEqual(
            c.host.claim(grant, replace(c.current, pr=7)),
            "pre-bound",
        )

    def test_unknown_assignment_check_and_plan(self):
        c = self.c
        done = {"passed": True, "receipt": "r"}
        self.assertEqual(
            c.host.finish_check("none", "author", c.current, c.key, **done),
            "unknown assignment",
        )
        self.assertEqual(
            c.host.finish_check("demo", "author", c.current, "none", **done),
            "unknown check",
        )
        self.assertEqual(
            c.host.attempt("none", "author", c.current, "edit", host_allowed=True),
            "unknown assignment",
        )
        self.sql("DELETE FROM required_check")
        self.assertEqual(c.act("edit"), "missing check plan")

    def test_draft_needs_a_real_number(self):
        c = self.c
        c.finish(c.receipt())
        with patch.object(stage, "run_package", c.fake):
            packet = c.prepare()
        back = c.readback(packet) | {
            "number": 0,
            "url": "https://github.com/demo/app/pull/0",
        }
        self.assertEqual(c.act("open-draft", pr_result=0, readback=back), "missing PR")


class Prepare(Prepared):
    def test_checkout_must_match_the_claim(self):
        c = self.c
        c.finish(c.receipt())
        with patch.object(stage, "run_package") as workflow:
            (c.tree / "name.py").write_text("changed")
            with self.refuses("working tree"):
                c.prepare()
            c.git("checkout", "-q", "name.py")
            c.git("remote", "set-url", "origin", "https://github.com/demo/other.git")
            with self.refuses("wrong repository"):
                c.prepare()
            c.git("remote", "set-url", "origin", "git@github.com:demo/app.git")
            c.git("switch", "-qc", "fix/other")
            with self.refuses("wrong branch"):
                c.prepare()
            c.git("switch", "-q", "fix/input")
            c.current = replace(c.current, base=c.main)
            with self.refuses("stale binding"):
                c.prepare()
            workflow.assert_not_called()

    def test_grant_needs_a_method_for_each_condition(self):
        c = self.c
        for number, plan in enumerate(
            (
                None,
                replace(c.grant.plan, methods=()),
                replace(c.grant.plan, methods=((),)),
            )
        ):
            c.host.cancel("demo")
            ref = f"plan-{number}"
            self.assertEqual(
                c.host.claim(replace(c.grant, ref=ref, plan=plan), c.current), "claimed"
            )
            with self.refuses("missing evidence plan"):
                stage.prepare(
                    c.host, ref, "author", c.current, fixture.DRAFT, host_allowed=True
                )
            c.host.cancel(ref)

    def test_checks_stay_fixed_around_the_workflow(self):
        c = self.c
        c.finish(c.receipt())

        def move(request):
            self.sql("UPDATE required_check SET receipt='other'")
            return c.fake(request)

        with (
            patch.object(stage, "run_package", move),
            self.refuses("checks changed"),
        ):
            c.prepare()
        self.sql("UPDATE required_check SET name='other'")
        with self.refuses("changed check plan"):
            c.prepare()

    def test_handoff_checks_permission_and_revision(self):
        c = self.c

        def hand_over(allowed=True):
            return stage.for_publication(
                c.host, "demo", "author", c.current, c.root, host_allowed=allowed
            )

        with self.refuses("host refused"):
            hand_over(allowed=False)
        c.finish(c.receipt())
        with patch.object(stage, "run_package", c.fake):
            c.prepare()
        with (
            patch.object(stage, "revision", return_value={}),
            self.refuses("revision changed"),
        ):
            hand_over()

    def test_workflow_answer_must_match_the_request(self):
        build = {"policy": {"build": fixture.BUILD}}
        packages = {"packages": [{"name": "sdlc", "hash": fixture.BUILD}]}

        def answer(run=None, extra=(), given=build):
            artifacts = [
                ("plan", {"package": {"hash": fixture.BUILD}}),
                ("input", given),
                ("preparation", {}),
                *extra,
            ]
            return {
                "run": {"id": 4, "status": "finished", "pipeline": "sdlc.prepare"}
                | (run or {}),
                "artifacts": [
                    {"kind": k, "run_id": 4, "body": json.dumps(v)}
                    for k, v in artifacts
                ],
            }

        for reason, result in [
            ("did not finish", answer(run={"status": "failed"})),
            ("did not finish", answer(run={"pipeline": "sdlc.review"})),
            ("expected one", answer(extra=[("plan", {})])),
            ("wrong workflow input", answer(given={})),
        ]:
            with (
                patch.object(stage, "trinket", side_effect=[packages, result]),
                self.refuses(reason),
            ):
                stage.run_sdlc("sdlc.prepare", build, "preparation")
        request = {k: {} for k in ("scope", "revision", "policy", "checks")}
        good = request | {"schema": 1, "status": "prepared"}
        for reason, change in [
            ("unsupported", {"schema": 2}),
            ("unsupported", {"status": "maybe"}),
            *(("wrong " + key, {key: "other"}) for key in request),
        ]:
            with (
                patch.object(stage, "run_sdlc", return_value=(good | change, 1)),
                self.refuses(reason),
            ):
                stage.run_package(request)


class Review(Refusals):
    def setUp(self):
        self.r = reviews.Review()
        self.r.setUp()
        self.addCleanup(self.r.doCleanups)
        self.c = self.r.case

    def test_review_needs_permission_and_its_own_draft(self):
        with self.refuses("host refused"):
            self.r.run_review(allowed=False)
        with (
            patch.object(self.c.host, "attempt", return_value="conflict"),
            self.refuses("conflict"),
        ):
            self.r.run_review()
        self.c.current = replace(self.c.current, pr=None)
        with self.refuses("no prepared draft"):
            self.r.run_review()
        self.r.launch.assert_not_called()

    def test_saved_review_still_needs_permission(self):
        self.r.run_review()
        with self.refuses("host refused"):
            self.r.run_review(allowed=False)

    def test_another_reviewer_cannot_use_the_reservation(self):
        def replaced(*args):
            with write(self.c.host.path) as db:
                db.execute("UPDATE claim SET reviewer='other'")
            return self.r.workflow(*args)

        self.r.package.side_effect = replaced
        with self.refuses("wrong reviewer"):
            self.r.run_review()
        self.r.launch.assert_not_called()

    def test_collection_must_answer_its_binding(self):
        for result in (
            {"binding": {"pr": 1}, "reviewer": "clear"},
            {"binding": {}, "reviewer": "fine"},
        ):
            self.r.package.side_effect = None
            self.r.package.return_value = (result, 1)
            with self.refuses("wrong review result"):
                review.collect({}, [])


class NativeReview(Refusals):
    """Runs a stand-in codex, so no model is called."""

    def setUp(self):
        self.c = fixture.Preparation()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)

    def run_codex(self, action="", merge_base=None):
        c = self.c
        folder = c.root / "bin"
        folder.mkdir(exist_ok=True)
        script = folder / "codex"
        script.write_text(
            f"""#!{sys.executable}
import json, subprocess, sys
from pathlib import Path
def say(command):
    out = subprocess.check_output(command, text=True)
    print(json.dumps({{"type": "item.completed", "item": {{"type": "command_execution",
        "exit_code": 0, "command": " ".join(command), "aggregated_output": out}}}}))
print(json.dumps({{"type": "thread.started", "thread_id": "t"}}))
say(["git", "rev-parse", "HEAD"])
say(["git", "diff", "{c.parent}", "{c.head}"])
print(json.dumps({{"type": "turn.completed"}}))
Path(sys.argv[sys.argv.index("-o") + 1]).write_text("No findings")
{action}
"""
        )
        script.chmod(0o700)
        revision = {
            "base": c.base,
            "head": c.head,
            "mergeBase": merge_base or c.parent,
        }
        path = str(folder) + os.pathsep + os.environ["PATH"]
        with patch.dict(os.environ, {"PATH": path}):
            return review.native_review(
                c.tree, {"binding": {"revision": revision}, "prompt": "Inspect"}
            )

    def test_complete_only_for_an_untouched_snapshot(self):
        result = self.run_codex()
        self.assertEqual((result["status"], result["raw"]), ("complete", "No findings"))
        failed = self.run_codex("sys.exit(3)")
        self.assertEqual(failed["status"], "failed")
        self.assertIn("exited 3", failed["reason"])
        with self.refuses("snapshot mismatch"):
            self.run_codex(merge_base=self.c.main)
        with self.refuses("checkout changed"):
            self.run_codex("Path('note').write_text('x')")


class Repair(Refusals):
    def setUp(self):
        self.r = repairs.BoundedRepair()
        self.r.setUp()
        self.addCleanup(self.r.doCleanups)
        self.c = self.r.case

    def sql(self, statement, *values):
        with write(self.c.host.path) as db:
            db.execute(statement, values)

    def answer(self, **change):
        def workflow(*args):
            result, run = self.r.workflow(*args)
            return result | change, run

        self.r.package.side_effect = workflow

    def start(self):
        self.r.begin()
        self.r.change()
        self.r.recheck()

    def test_begin_needs_the_current_review(self):
        prior = self.r.prior
        self.r.prior = replace(prior, base=self.c.main)
        with self.refuses("stale binding"):
            self.r.begin()
        self.r.prior = prior
        saved = self.r.saved
        binding = saved["binding"]
        for change in (
            {"pr": 43},
            {"scope": binding["scope"] | {"assignment": "other"}},
            {"policy": binding["policy"] | {"version": "p2"}},
            {"policy": binding["policy"] | {"build": "b" * 64}},
            {"revision": binding["revision"] | {"paths": ["other.py"]}},
        ):
            self.sql(
                "UPDATE independent_review SET result=?",
                json.dumps(saved | {"binding": binding | change}),
            )
            with self.refuses("stale review"):
                self.r.begin()
        self.sql("DELETE FROM independent_review")
        with self.refuses("missing review receipt"):
            self.r.begin()
        self.r.package.assert_not_called()

    def test_begin_checks_the_answer_and_the_tip(self):
        self.answer(binding={})
        with self.refuses("wrong repair binding"):
            self.r.begin()
        self.answer()
        rev = self.r.saved["binding"]["revision"]
        with (
            patch.object(repair, "revision", side_effect=[rev, {}]),
            self.refuses("reviewed tip moved"),
        ):
            self.r.begin()
        self.assertEqual(self.r.attempt("edit", self.r.prior), "outside grant")

    def test_finish_needs_a_descendant_of_the_reviewed_tip(self):
        self.r.begin()
        self.r.next = self.r.prior
        with self.refuses("not a repair revision"):
            self.r.finish()
        self.c.git("commit", "-q", "--amend", "-m", "fix: another history")
        self.r.next = replace(self.r.prior, head=self.c.git("rev-parse", "HEAD"))
        with self.refuses("descend"):
            self.r.finish()

    def test_finish_needs_a_known_check_in_the_tip(self):
        self.r.plans[0]["check"]["path"] = "./"
        self.r.begin()
        head = self.c.commit("name.py", "def keep(value): return 'old'\n")
        self.r.next = replace(self.r.prior, head=head)
        self.r.key = repairs.check_id("demo", self.r.next, "p1", "input")
        self.r.recheck()
        with self.refuses("unknown repair check"):
            self.r.finish(proofs=[{"cause": "other"}])
        with self.refuses("must be in the repaired tip"):
            self.r.finish()

    def test_finish_rechecks_authority_answer_and_tip(self):
        self.start()
        back = self.r.review.back
        calls = []

        def swap():
            calls.append(1)
            if len(calls) == 2:
                grant = replace(self.c.grant, exclusions=())
                self.sql("UPDATE claim SET authority=?", repair.encode(grant))
            return back

        with self.refuses("authority changed"):
            repair.finish(
                self.c.host,
                "demo",
                "author",
                self.r.next,
                swap,
                host_allowed=True,
                draft={},
                proofs=[{"cause": "name", "runs": []}],
            )
        self.assertEqual(self.r.package.call_count, 1)

    def test_finish_refuses_another_answer(self):
        for number, change in enumerate(
            (
                {"stage": "eligible"},
                {"tipReviewed": True},
                {"head": "f" * 40},
                {"reviewedHead": "f" * 40},
            )
        ):
            if number:
                self.sql("UPDATE claim SET phase='repairing'")
            else:
                self.start()
            self.answer(**change)
            with self.refuses("wrong repair result"):
                self.r.finish()
        self.sql("UPDATE claim SET phase='repairing'")
        self.answer()
        after = repair.revision(self.r.next, "feat/parent")
        with (
            patch.object(repair, "revision", side_effect=[after, {}]),
            self.refuses("repair tip moved"),
        ):
            self.r.finish()
        self.assertIsNone(self.c.host.repair_result("demo"))


if __name__ == "__main__":
    unittest.main()
