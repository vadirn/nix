"""The worker with a stand-in for GitHub, the Trinket client, the reviewer and the check run."""

import json
import subprocess
import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "home/agents/scripts"))
import deliver
import delivery_worker as worker
import test_preparation as prep
import test_stage_recovery as recovery
from delivery_guard import Host, draft_rows, write

RULES = {
    "sdlc": prep.BUILD,
    "repositories": {
        "demo/app": {
            "checks": {
                "types": {"run": ["types"], "always": True},
                "tests": {"run": ["tests", "{file}"], "files": ["test_*.py"]},
            }
        }
    },
}


class GitHub:
    """One PR at most, with the faults a real destination can show."""

    def __init__(self, case):
        self.case = case
        self.tip = case.c.base
        self.pr = None
        self.created = self.pushed = 0
        self.refuse_text = self.refuse_push = None
        self.lose_reply = self.hide = False
        self.read_fails = 0

    def __call__(self, checkout, repository, branch, base_branch):
        self.branch, self.base_branch = branch, base_branch
        return self

    def base(self):
        return self.tip

    def read(self, number=None):
        if self.read_fails:
            self.read_fails -= 1
            raise subprocess.CalledProcessError(1, "gh", stderr="offline")
        return None if self.hide else self.pr

    def check_text(self, title, file):
        if self.refuse_text:
            raise ValueError("PR text refused: " + self.refuse_text)

    def push(self, head):
        if self.refuse_push:
            raise subprocess.CalledProcessError(1, "git", stderr=self.refuse_push)
        self.pushed += 1
        self.head = head

    def publish(self, title, file):
        self.created += 1
        self.pr = {
            "url": "https://github.com/demo/app/pull/42",
            "number": 42,
            "state": "OPEN",
            "isDraft": True,
            "baseRefName": self.base_branch,
            "baseRefOid": self.tip,
            "headRefName": self.branch,
            "headRefOid": self.case.c.head,
            "title": title,
            "body": file.read_text(),
        }
        if self.lose_reply:
            self.lose_reply = False
            raise subprocess.TimeoutExpired("gh", 60)


class Work(unittest.TestCase):
    def setUp(self):
        self.c = c = prep.Preparation()
        c.setUp()
        self.addCleanup(c.doCleanups)
        c.head = c.commit("test_name.py", "")
        self.engine = recovery.Recovery()
        self.engine.c = c
        self.engine.jobs, self.engine.run_fails = {}, False
        self.state, self.inbox = c.root / "state", c.root / "inbox"
        for folder in (self.state, self.inbox):
            folder.mkdir(mode=0o700)
        self.path = c.root / "worker.sqlite"
        self.github = GitHub(self)
        self.told, self.checked, self.reviews = [], [], []
        self.problem, self.check_passes, self.die = None, True, False
        self.blocked = self.unfinished = False
        self.during, self.rules = None, RULES
        self.compare = lambda *args: self.fail("unexpected design comparison")
        self.person("please open a draft")

    def person(self, text, session="s", client="claude"):
        time.sleep(0.002)
        deliver.record_prompt(
            client, {"session_id": session, "prompt": text}, self.state
        )

    def check(self, checkout, revision, entry, install, key, state):
        self.checked.append(key)
        if self.during:
            self.during()
        if self.die:
            raise KeyboardInterrupt
        receipt = {"id": key, "summary": "ran", "status": "passed"}
        if self.unfinished:
            return False, receipt | {"summary": "no network", "unfinished": True}
        return self.check_passes, receipt

    def invoke(self, op, *args, body=None):
        answer = self.engine.invoke(op, *args, body=body)
        if op == "show" and self.blocked:
            for item in answer["artifacts"]:
                if item["kind"] == "preparation":
                    value = json.loads(item["body"]) | {
                        "status": "blocked",
                        "gaps": ["tests: No passing result"],
                    }
                    item["body"] = json.dumps(value)
        return answer

    def review(self, checkout, plan):
        self.reviews.append(plan["binding"]["revision"]["head"])
        return {"status": "unavailable", "raw": None}

    def go(self):
        """A new process each time: only the database and the inbox survive."""
        worker.Worker(
            Host(self.path),
            self.rules,
            state=self.state,
            inbox=self.inbox,
            github=self.github,
            review=self.review,
            compare=self.compare,
            invoke=self.invoke,
            ready=lambda rules, state: self.problem,
            tell=lambda *text: self.told.append(text),
            check=self.check,
            pause=0,
        ).once()

    def request(self, **changes):
        return {
            "action": "assign",
            "client": "claude",
            "session": "s",
            "at": time.time(),
            "checkout": str(self.c.tree),
            "base_branch": "feat/parent",
            "work": "APP-1",
            "conditions": [{"text": prep.CONDITION, "kind": "fix"}],
            "exclusions": ["whitespace"],
            "tests": [
                {
                    "check": "tests",
                    "file": "test_name.py",
                    "proofs": [
                        {
                            "condition": prep.CONDITION,
                            "method": "tip",
                            "test": "empty",
                            "input": "an empty name",
                        }
                    ],
                }
            ],
            "draft": prep.DRAFT,
        } | changes

    def ask(self, request=None, **changes):
        request = request or self.request(**changes)
        key = uuid4().hex
        (self.inbox / f"{key}.json").write_text(json.dumps(request))
        self.go()
        return self.rows("SELECT * FROM delivery_request WHERE id=?", key)[0]

    def rows(self, sql, *values):
        with write(self.path) as db:
            return [dict(r) for r in db.execute(sql, values)]

    def job(self):
        return self.rows("SELECT * FROM delivery_job ORDER BY rowid DESC")[0]

    def claims(self):
        return self.rows("SELECT * FROM claim") if self.path.exists() else []

    def soon(self):
        with write(self.path) as db:
            db.execute("UPDATE delivery_job SET retry_at=0")

    # The whole way

    def test_one_request_becomes_one_reviewed_draft(self):
        answer = self.ask()
        self.assertTrue(answer["accepted"], answer["answer"])
        job = self.job()
        self.assertEqual(job["outcome"], "The draft is open. The review is incomplete.")
        self.assertEqual(self.told, [(job["ref"], job["outcome"])])
        self.assertIsNone(job["attention"])
        self.assertEqual((self.github.created, self.github.pushed), (1, 1))
        self.assertEqual(self.github.head, self.c.head)
        self.assertEqual(self.reviews, [self.c.head])
        self.assertEqual(len(self.checked), 2)
        self.assertEqual(len(self.engine.jobs), 3)
        self.assertEqual(list(self.inbox.iterdir()), [])
        for _ in range(3):
            self.go()
        again = self.ask()
        self.assertIn("Already assigned", again["answer"])
        self.person("continue")
        self.assertIn(job["ref"], self.ask()["answer"])
        self.assertEqual((self.github.created, len(self.reviews)), (1, 1))
        self.assertEqual((len(self.checked), len(self.engine.jobs)), (2, 3))
        self.assertEqual(len(self.told), 1)

    def test_codex_uses_the_same_path(self):
        self.person("open a draft", "thread", "codex")
        self.ask(client="codex", session="thread")
        self.assertEqual(self.github.created, 1)
        grant = json.loads(self.claims()[0]["authority"])
        self.assertEqual(grant["principal"], "codex:thread")

    # Who may ask

    def test_no_person_no_assignment(self):
        self.person('<relay from="x">open a draft</relay>', "agent")
        for changes in (
            {"session": "agent"},
            {"session": "unknown"},
            {"client": "codex"},
            {"at": time.time() - 3600},
        ):
            self.assertFalse(self.ask(**changes)["accepted"], changes)
        self.assertEqual(self.claims(), [])

    def test_an_old_prompt_has_expired(self):
        deliver.record_prompt(
            "claude",
            {"session_id": "old", "prompt": "draft"},
            self.state,
            time.time() - worker.FRESH - 5,
        )
        self.assertIn("a day old", self.ask(session="old")["answer"])

    def test_bad_requests_change_nothing(self):
        part = prep.DRAFT["parts"][0]
        for changes, reason in (
            ({"base_branch": "fix/input"}, "wrong base"),
            ({"base_branch": "missing"}, "Refused"),
            ({"work": "x; rm"}, "wrong work item"),
            ({"conditions": []}, "each condition once"),
            ({"conditions": [{"text": "a", "kind": "prose"}]}, "cannot prove"),
            ({"conditions": [{"text": "other", "kind": "fix"}]}, "no agreed condition"),
            ({"exclusions": ["a\nb"]}, "single lines"),
            ({"tests": [{"check": "sh", "file": "test_name.py"}]}, "no approved check"),
            ({"tests": [{"check": "tests", "file": "test_no.py"}]}, "not a test file"),
            ({"draft": prep.DRAFT | {"title": "a\nb"}}, "single lines"),
            (
                {"draft": prep.DRAFT | {"parts": [part | {"files": ["README"]}]}},
                "does not touch",
            ),
            ({"base_branch": 5}, "wrong base"),
            ({"session": "unknown"}, "no prompt from a person"),
            ({"conditions": [{"text": "a", "kind": "fix"}] * 2}, "each condition once"),
            (
                {"conditions": [{"text": "a", "kind": "fix", "extra": ["full"]}]},
                "extra evidence",
            ),
            ({"draft": prep.DRAFT | {"description": " "}}, "fill the description"),
            ({"draft": prep.DRAFT | {"description": 5}}, "fill the description"),
            ({"draft": prep.DRAFT | {"parts": []}}, "write the guide"),
            ({"draft": prep.DRAFT | {"parts": [part | {"files": []}]}}, "not touch"),
            ({"draft": prep.DRAFT | {"parts": [part | {"check": "a\nb"}]}}, "single"),
            ({"tests": "all"}, "must be a list"),
            ({"exclusions": "whitespace"}, "single lines"),
            ({"exclusions": [5]}, "single lines"),
            ({"exclusions": [" "]}, "single lines"),
            ({"action": "merge", "ref": "none"}, "unknown assignment"),
            ({"client": ["claude"]}, "unknown chat"),
            ({"session": ["s"]}, "unknown chat"),
            ({"at": "yesterday"}, "wrong request time"),
            ({"at": True}, "wrong request time"),
            ({"at": time.time() + 3600}, "wrong request time"),
        ):
            answer = self.ask(**changes)
            self.assertFalse(answer["accepted"], changes)
            self.assertIn(reason, answer["answer"])
        (self.inbox / "broken.json").write_text("{")
        (self.inbox / "deep.json").write_text("[" * 200_000)
        (self.inbox / "huge.json").write_text(" " * 1_000_001 + "{}")
        good = self.c.root / "elsewhere.json"
        good.write_text(json.dumps(self.request()))
        (self.inbox / "link.json").symlink_to(good)
        self.go()
        answers = self.rows("SELECT accepted,answer FROM delivery_request")
        self.assertFalse(any(row["accepted"] for row in answers))
        self.assertTrue(any("too large" in row["answer"] for row in answers))
        self.assertTrue(any("not a request file" in row["answer"] for row in answers))
        self.assertEqual(list(self.inbox.iterdir()), [])
        self.assertEqual((self.claims(), self.checked), ([], []))

    def test_unapproved_repository_moved_base_and_dirty_tree(self):
        self.github.tip = "f" * 40
        self.assertIn("moved on GitHub", self.ask()["answer"])
        self.github.tip = self.c.base
        (self.c.tree / "stray").write_text("x")
        self.assertIn("working tree", self.ask()["answer"])
        (self.c.tree / "stray").unlink()
        self.c.git("remote", "set-url", "origin", "https://github.com/demo/other")
        self.assertIn("no approved checks", self.ask()["answer"])
        self.c.git("remote", "set-url", "origin", "https://example.org/demo/app")
        self.assertIn("not a GitHub repository", self.ask()["answer"])
        self.assertEqual(self.claims(), [])

    def test_only_a_feature_branch_with_new_work(self):
        self.c.git("switch", "-q", "main")
        self.assertIn("feature branch", self.ask()["answer"])
        self.c.git("switch", "-q", "--detach", self.c.head)
        self.assertIn("feature branch", self.ask()["answer"])
        self.c.git("switch", "-qc", "fix/nothing", self.c.parent)
        self.assertIn("nothing to deliver", self.ask()["answer"])
        self.c.git("switch", "-q", "fix/input")
        self.c.git("commit", "-q", "--allow-empty", "-m", "fix: change nothing")
        self.assertTrue(self.ask(work=None)["accepted"])
        self.assertTrue(self.job()["ref"].startswith("input-"))

    # Interruptions

    def test_not_ready_spends_nothing(self):
        self.problem = "Codex is signed out"
        self.assertTrue(self.ask()["accepted"])
        self.go()
        self.assertEqual((self.checked, self.engine.jobs), ([], {}))
        self.assertEqual(len(self.told), 1)
        self.problem = None
        self.go()
        self.assertEqual(self.github.created, 1)
        self.assertEqual(self.rows("SELECT note FROM delivery_worker")[0]["note"], None)
        self.problem = "Codex is signed out"
        self.go()
        self.assertEqual(self.rows("SELECT note FROM delivery_worker")[0]["note"], None)

    def test_a_check_that_died_waits_for_the_owner(self):
        self.die = True
        with self.assertRaises(KeyboardInterrupt):
            self.ask()
        self.die = False
        self.go()
        self.assertIn("was interrupted", self.job()["attention"])
        self.go()
        self.assertEqual(len(self.checked), 1)
        self.assertTrue(
            self.ask({**self.request(action="retry"), "ref": self.job()["ref"]})[
                "accepted"
            ]
        )
        self.assertEqual(len(self.checked), 3)
        self.assertEqual(self.github.created, 1)

    def test_a_saved_receipt_is_not_run_again(self):
        self.problem = "later"
        self.ask()
        self.problem = None
        host_finish = Host.finish_check
        Host.finish_check = lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt)
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.go()
        finally:
            Host.finish_check = host_finish
        self.assertEqual(len(self.checked), 1)
        self.go()
        self.assertEqual(len(self.checked), 2)
        self.assertEqual(self.github.created, 1)

    def test_a_lost_reply_from_github_creates_one_draft(self):
        self.github.lose_reply = True
        self.ask()
        self.assertIsNone(self.job()["outcome"])
        self.soon()
        self.go()
        self.assertEqual(
            self.job()["outcome"], "The draft is open. The review is incomplete."
        )
        self.assertEqual((self.github.created, len(self.reviews)), (1, 1))

    def test_an_unknown_effect_never_repeats(self):
        self.github.lose_reply = True
        self.ask()
        self.github.hide = True
        for _ in range(3):
            self.soon()
            self.go()
        self.assertIn("uncertain publication", self.job()["attention"])
        self.assertEqual(self.github.created, 1)
        self.assertEqual(self.reviews, [])

    def test_failed_reads_back_off_then_wait(self):
        self.github.read_fails = 100
        self.ask()
        self.assertEqual(self.job()["failures"], 1)
        self.assertGreater(self.job()["retry_at"], time.time() + 60)
        self.go()
        self.assertEqual(self.job()["failures"], 1)
        for _ in range(worker.MAX_FAILURES):
            self.soon()
            self.go()
        self.assertIn("offline", self.job()["attention"])
        self.assertEqual(self.github.created, 0)

    def test_one_retry_covers_one_interruption(self):
        self.die = True
        with self.assertRaises(KeyboardInterrupt):
            self.ask()
        self.go()
        retry = {**self.request(action="retry"), "ref": self.job()["ref"]}
        with self.assertRaises(KeyboardInterrupt):
            self.ask(retry)
        self.assertEqual(len(self.checked), 2)
        for _ in range(3):
            self.go()
        self.assertEqual(len(self.checked), 2)
        self.assertIn("was interrupted", self.job()["attention"])

    def test_a_retry_for_another_reason_covers_no_interruption(self):
        self.problem = "later"
        self.ask()
        self.problem = None
        (self.c.tree / "stray").write_text("x")
        self.go()
        self.assertIn("working tree", self.job()["attention"])
        (self.c.tree / "stray").unlink()
        self.die = True
        with self.assertRaises(KeyboardInterrupt):
            self.ask({**self.request(action="retry"), "ref": self.job()["ref"]})
        self.go()
        self.assertEqual(len(self.checked), 1)
        self.assertIn("was interrupted", self.job()["attention"])

    def test_a_check_that_could_not_run_can_be_retried(self):
        self.unfinished = True
        self.ask()
        self.assertIn("could not run. no network", self.job()["attention"])
        self.assertEqual(self.rows("SELECT * FROM delivery_receipt"), [])
        self.unfinished = False
        self.ask({**self.request(action="retry"), "ref": self.job()["ref"]})
        self.assertEqual(self.github.created, 1)

    def test_a_failed_check_runs_again_only_for_a_new_prompt(self):
        self.check_passes = False
        self.blocked = True
        self.ask()
        first = self.job()
        self.assertEqual(self.github.created, 0)
        self.check_passes, self.blocked = True, False
        self.assertIn("Already assigned", self.ask()["answer"])
        self.person("try that again")
        self.assertIn("Assigned", self.ask()["answer"])
        self.assertNotEqual(self.job()["ref"], first["ref"])
        self.assertEqual(self.github.created, 1)

    def test_a_pass_that_died_while_assigning_leaves_nothing_stuck(self):
        self.problem = "later"
        real = Host.claim

        def claim(*args):
            real(*args)
            raise KeyboardInterrupt

        Host.claim = claim
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.ask()
        finally:
            Host.claim = real
        ref = self.job()["ref"]
        self.assertEqual(self.claims()[0]["ref"], ref)
        self.go()
        done = self.rows("SELECT * FROM delivery_request")[0]
        self.assertTrue(done["accepted"], done["answer"])
        self.assertEqual([c["phase"] for c in self.claims()], ["draft"])
        answer = self.ask({**self.request(action="withdraw"), "ref": ref})
        self.assertTrue(answer["accepted"])
        self.person("open it after all")
        self.problem = None
        self.assertTrue(self.ask()["accepted"])
        self.assertEqual(self.github.created, 1)

    def test_a_half_written_handoff_does_not_block_the_next_pass(self):
        self.problem = "later"
        self.ask()
        self.problem = None
        folder = self.state / "drafts" / self.job()["ref"]
        folder.mkdir(parents=True)
        (folder / "pr.partial").write_text("half")
        self.go()
        self.assertEqual((self.github.pushed, self.github.created), (1, 1))

    # Refusals

    def test_a_commit_made_after_the_checks_is_never_pushed(self):
        self.github.refuse_text = "too long"
        self.ask()
        self.github.refuse_text = None
        self.c.commit("secret.txt", "x")
        self.ask({**self.request(action="retry"), "ref": self.job()["ref"]})
        self.assertIn("stale", self.job()["attention"])
        self.assertEqual((self.github.pushed, self.github.created), (0, 0))

    def test_the_last_look_comes_after_the_text_check(self):
        real = self.github.check_text
        for change, reason in (
            (lambda: setattr(self.github, "tip", "f" * 40), "parent moved"),
            (lambda: self.c.commit("late", "x"), "late"),
        ):
            with self.subTest(reason):
                self.setUp()
                self.github.check_text = lambda *a, change=change: change()
                self.ask()
                self.assertTrue(self.job()["attention"])
                self.assertEqual((self.github.pushed, self.github.created), (0, 0))
        self.github.check_text = real

    def test_a_rule_taken_back_stops_the_check(self):
        rule = RULES["repositories"]["demo/app"]
        for rules, reason in (
            ({"sdlc": prep.BUILD, "repositories": {}}, "no longer an approved check"),
            (
                RULES | {"repositories": {"demo/app": rule | {"install": ["x"]}}},
                "no longer an approved check",
            ),
            (RULES | {"sdlc": "b" * 64}, "sdlc build changed"),
        ):
            with self.subTest(reason):
                self.setUp()
                self.problem = "later"
                self.ask()
                self.problem, self.rules = None, rules
                self.go()
                self.assertIn(reason, self.job()["attention"])
                self.assertEqual((self.checked, self.engine.jobs), ([], {}))

    def test_refused_text_or_push_publishes_nothing(self):
        self.github.refuse_text = "too long"
        self.ask()
        self.assertIn("too long", self.job()["attention"])
        self.assertEqual((self.github.pushed, self.github.created), (0, 0))
        self.github.refuse_text, self.github.refuse_push = None, "bad branch name"
        self.ask({**self.request(action="retry"), "ref": self.job()["ref"]})
        self.assertIn("bad branch name", self.job()["attention"])
        self.assertEqual(self.github.created, 0)
        self.github.refuse_push = None
        self.ask({**self.request(action="retry"), "ref": self.job()["ref"]})
        self.assertEqual(self.github.created, 1)

    def test_missing_proof_stays_unpublished_and_can_be_corrected(self):
        self.blocked = True
        self.ask()
        first = self.job()
        self.assertIn("not published. tests: No passing result", first["attention"])
        self.assertEqual((self.github.pushed, self.github.created), (0, 0))
        self.blocked = False
        self.assertTrue(self.ask(exclusions=["spaces"])["accepted"])
        self.assertEqual(self.github.created, 1)
        old = self.rows("SELECT * FROM delivery_job WHERE ref=?", first["ref"])[0]
        self.assertIn("replaced by", old["outcome"])

    def test_missing_proof_found_by_a_pass_that_died_is_not_pushed(self):
        self.blocked = True
        real = prep.stage.save_preparation

        def save(*args):
            real(*args)
            raise KeyboardInterrupt

        with (
            patch.object(prep.stage, "save_preparation", save),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.ask()
        self.go()
        self.assertIn("not published", self.job()["attention"])
        self.assertEqual((self.github.pushed, self.github.created), (0, 0))

    def test_an_assignment_can_be_corrected_more_than_once(self):
        self.problem = "later"
        self.assertTrue(self.ask()["accepted"])
        self.assertTrue(self.ask(exclusions=["b"])["accepted"])
        self.assertTrue(self.ask(exclusions=["c"])["accepted"])
        self.c.head = self.c.commit("more", "x")
        answer = self.ask(exclusions=["c"])["answer"]
        self.assertTrue(answer.startswith("Assigned"), answer)
        self.person("and now?")
        self.assertIn("Already assigned", self.ask(exclusions=["c"])["answer"])
        self.assertTrue(self.ask(exclusions=["d"])["answer"].startswith("Assigned"))
        self.assertTrue(self.ask(exclusions=["c"])["answer"].startswith("Assigned"))
        live = [c for c in self.claims() if c["phase"] != "cancelled"]
        self.assertEqual(len(live), 1)

    def test_a_checkout_held_outside_the_worker_is_refused(self):
        self.ask(checkout="nowhere")
        self.c.git("worktree", "add", "-q", "-b", "fix/b", str(self.c.root / "b"))
        host = Host(self.path)
        current = replace(self.c.current, head=self.c.head)
        host.claim(replace(self.c.grant, ref="other"), current)
        self.assertIn("claim refused", self.ask()["answer"])
        self.assertTrue(self.ask(checkout=str(self.c.root / "b"))["accepted"])

    def test_a_pass_that_runs_out_of_time_continues_later(self):
        waits, real = [], self.invoke

        def running(op, *args, body=None):
            answer = real(op, *args, body=body)
            if op == "show":
                answer["run"]["status"] = "running"
            return answer

        clock = [0]
        now, rest = time.time, time.sleep

        def sleep(seconds):
            # `subprocess` naps through the same function. The worker's own pause is 0.
            if seconds:
                return rest(seconds)
            waits.append(seconds)
            clock[0] += 10_000

        self.invoke = running
        with (
            patch.object(worker.time, "sleep", sleep),
            patch.object(worker.time, "time", lambda: now() + clock[0]),
        ):
            (self.inbox / "a.json").write_text(json.dumps(self.request()))
            self.go()
        self.assertEqual((len(waits), self.told), (1, []))
        self.assertIsNone(self.job()["outcome"])
        self.invoke = real
        self.go()
        self.assertEqual(self.github.created, 1)

    def test_a_refusal_by_the_host_stops_the_draft(self):
        for name in ("attempt", "finish_check"):
            with self.subTest(name):
                self.setUp()
                with patch.object(Host, name, lambda *a, **k: "not now"):
                    self.ask()
                self.assertEqual(self.job()["attention"], "not now")
                self.assertEqual(self.github.pushed, 0)
        self.setUp()
        real = Host.attempt

        def attempt(*args, **kwargs):
            asked = args[4]
            return "not now" if asked == "test-repair" else real(*args, **kwargs)

        with patch.object(Host, "attempt", attempt):
            self.ask()
        self.assertEqual((self.job()["attention"], self.checked), ("not now", []))
        self.setUp()
        self.github.refuse_text = "too long"
        self.ask()
        self.github.refuse_text = None
        self.go()
        self.assertEqual(self.github.pushed, 0)
        with write(self.path) as db:
            db.execute("UPDATE delivery_stage SET stopped='refused'")
        self.ask({**self.request(action="retry"), "ref": self.job()["ref"]})
        self.assertEqual(self.job()["attention"], "refused")
        self.assertEqual(self.github.pushed, 0)

    def test_a_request_is_answered_once(self):
        self.problem = "later"
        key = uuid4().hex
        for _ in range(2):
            (self.inbox / f"{key}.json").write_text(json.dumps(self.request()))
            self.go()
        self.assertEqual(len(self.rows("SELECT * FROM delivery_request")), 1)
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_a_moved_parent_stops_before_the_push(self):
        self.problem = "later"
        self.ask()
        self.problem = None
        self.github.tip = "f" * 40
        self.go()
        self.assertIn("parent moved", self.job()["attention"])
        self.assertEqual((self.github.pushed, self.github.created), (0, 0))

    def test_an_existing_pr_is_left_alone(self):
        self.github.pr = {"number": 7, "state": "OPEN"}
        self.ask()
        self.assertIn("already has a PR", self.job()["attention"])
        self.assertEqual((self.github.pushed, self.github.created), (0, 0))

    def test_withdrawal_holds_until_a_person_asks_again(self):
        self.problem = "later"
        self.ask()
        ref = self.job()["ref"]
        self.assertTrue(
            self.ask({**self.request(action="withdraw"), "ref": ref})["accepted"]
        )
        self.problem = None
        self.go()
        self.assertEqual((self.checked, self.github.created), ([], 0))
        self.assertFalse(
            self.ask({**self.request(action="retry"), "ref": ref})["accepted"]
        )
        self.assertIn("withdrawn", self.ask()["answer"])
        self.assertEqual(self.github.created, 0)
        self.person("ok, do open it")
        self.assertTrue(self.ask()["accepted"])
        self.assertEqual(self.github.created, 1)

    def test_a_withdrawal_stops_the_running_pass(self):
        def withdraw():
            self.during = None
            body = {**self.request(action="withdraw"), "ref": self.job()["ref"]}
            (self.inbox / "stop.json").write_text(json.dumps(body))

        self.during = withdraw
        self.ask()
        self.assertEqual(len(self.checked), 1)
        self.assertEqual((self.github.pushed, self.github.created), (0, 0))
        self.assertIsNone(self.job()["attention"])
        self.assertEqual(self.claims()[0]["phase"], "cancelled")

    def test_a_withdrawal_stops_the_next_visible_step(self):
        for step, seen in (
            ("check_text", (0, 0, 0)),
            ("push", (1, 0, 0)),
            ("publish", (1, 1, 0)),
            ("read", (1, 1, 0)),
        ):
            with self.subTest(step):
                self.setUp()
                real = getattr(self.github, step)

                def during(*args, real=real, step=step):
                    found = real(*args)
                    # The last read before the review comes once the review is reserved.
                    if step == "read" and self.claims()[0]["phase"] != "pending":
                        return found
                    body = {**self.request(action="withdraw"), "ref": self.job()["ref"]}
                    (self.inbox / "stop.json").write_text(json.dumps(body))
                    return found

                setattr(self.github, step, during)
                self.ask()
                made = self.github.pushed, self.github.created, len(self.reviews)
                self.assertEqual(made, seen)
                self.assertIsNone(self.job()["attention"])
                self.assertEqual(self.claims()[0]["phase"], "cancelled")

    def test_an_older_prompt_cannot_bring_withdrawn_work_back(self):
        self.problem = "later"
        self.person("something else", "t")
        self.ask()
        self.ask({**self.request(action="withdraw"), "ref": self.job()["ref"]})
        other = self.c.root / "second"
        self.c.git("worktree", "add", "-q", "-b", "fix/copy", str(other), self.c.head)
        for changes in (
            {"session": "t"},
            {"exclusions": ["other"]},
            {"checkout": str(other), "exclusions": ["other"]},
        ):
            self.assertIn("withdrawn", self.ask(**changes)["answer"], changes)
        away = "UPDATE claim SET binding=json_set(binding,'$.checkout','/x'"
        for change, answer in (
            (",'$.head','f'", "withdrawn"),
            (",'$.branch','fix/z'", "Assigned"),
        ):
            with write(self.path) as db:
                db.execute(away + change + ") WHERE phase='cancelled'")
            self.assertIn(answer, self.ask(exclusions=["second"])["answer"])
        ref = self.job()["ref"]
        self.ask({**self.request(action="withdraw"), "ref": ref})
        with write(self.path) as db:
            db.execute(away + ",'$.repository','demo/z') WHERE phase='cancelled'")
        self.assertTrue(self.ask(exclusions=["third"])["accepted"])
        self.ask({**self.request(action="withdraw"), "ref": self.job()["ref"]})
        self.person("open it after all", "t")
        self.assertTrue(self.ask(session="t")["accepted"])

    def test_another_branch_waits_for_this_checkout(self):
        self.problem = "later"
        self.ask()
        self.c.git("switch", "-qc", "fix/next")
        self.c.head = self.c.commit("more", "x")
        self.assertIn("already holds", self.ask()["answer"])
        self.ask({**self.request(action="withdraw"), "ref": self.job()["ref"]})
        self.assertIn("withdrawn", self.ask()["answer"])

    def test_two_checkouts_work_side_by_side(self):
        self.problem = "later"
        self.ask()
        other = self.c.root / "second"
        self.c.git("worktree", "add", "-q", "-b", "fix/copy", str(other), self.c.head)
        self.assertTrue(self.ask(checkout=str(other))["accepted"])
        phases = [c["phase"] for c in self.claims()]
        self.assertEqual(phases, ["draft", "draft"])
        self.problem, self.told = None, []
        self.go()
        jobs = self.rows("SELECT ref FROM delivery_job ORDER BY rowid")
        self.assertEqual([t[0].split()[0] for t in self.told], [j["ref"] for j in jobs])

    def test_withdrawing_a_waiting_draft_ends_it(self):
        self.github.refuse_text = "too long"
        self.ask()
        body = {**self.request(), "ref": self.job()["ref"]}
        self.assertTrue(self.ask({**body, "action": "withdraw"})["accepted"])
        self.assertIn("not waiting", self.ask({**body, "action": "retry"})["answer"])
        self.problem = "Codex is signed out"
        self.go()
        self.assertEqual(self.rows("SELECT note FROM delivery_worker")[0]["note"], None)

    def test_retry_needs_a_waiting_assignment(self):
        self.problem = "later"
        self.ask()
        retry = {**self.request(action="retry"), "ref": self.job()["ref"]}
        self.assertIn("not waiting", self.ask(retry)["answer"])
        self.assertIn("unknown", self.ask({**retry, "ref": "none"})["answer"])
        self.assertIn(
            "unknown action", self.ask({**retry, "action": "merge"})["answer"]
        )

    def test_another_chat_cannot_take_the_checkout(self):
        self.problem = "later"
        self.ask()
        self.person("open a draft", "t")
        ref = self.job()["ref"]
        self.assertIn(ref, self.ask(session="t")["answer"])
        other = self.ask(session="t", exclusions=["other"])["answer"]
        self.assertIn("already holds", other)
        self.assertEqual(len(self.claims()), 1)
        self.problem = None
        self.go()
        self.assertEqual(self.github.created, 1)
        self.assertIn("already holds", self.ask(exclusions=["other"])["answer"])

    def test_bloody_prs_shows_why_an_open_draft_waits(self):
        self.ask()
        with write(self.path) as db:
            self.assertEqual(next(draft_rows(db))["gaps"], [])
            for change, gap in (
                ("outcome=NULL", None),
                ("failures=2", "a step failed and will be tried again"),
                ("attention='the base moved'", "the base moved"),
                ("withdrawn=1", None),
                ("withdrawn=0,outcome='done'", None),
            ):
                db.execute("UPDATE delivery_job SET " + change)
                self.assertEqual(next(draft_rows(db))["gaps"], [gap] if gap else [])
            db.execute("UPDATE delivery_job SET outcome=NULL,attention=NULL")
            db.execute("DELETE FROM delivery_worker")
            db.execute("INSERT INTO delivery_worker VALUES('Codex is signed out')")
            self.assertEqual(next(draft_rows(db))["gaps"], ["Codex is signed out"])
            for table in ("delivery_job", "delivery_worker"):
                db.execute(f"DROP TABLE {table}")
            self.assertEqual(next(draft_rows(db))["gaps"], [])


class Commands(unittest.TestCase):
    """The real GitHub class against a recorded shell."""

    def setUp(self):
        self.calls, self.answers = [], []
        real = worker.run
        self.addCleanup(setattr, worker, "run", real)
        worker.run = lambda *a, **k: (self.calls.append((a, k)), self.answers.pop(0))[1]
        self.github = worker.GitHub("/work", "demo/app", "fix/input", "main")

    def test_a_missing_base_and_the_exact_ref(self):
        self.answers = ["abc\trefs/heads/main", "abc\trefs/heads/x/refs/heads/main", ""]
        self.assertEqual(self.github.base(), "abc")
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.github.base()

    def test_forks_are_ignored_and_two_prs_refused(self):
        own = {"number": 1, "isCrossRepository": False}
        fork = {"number": 2, "isCrossRepository": True}
        self.answers = [json.dumps(r) for r in ([own, fork], [fork], [own, own])]
        self.assertEqual(self.github.read(), {"number": 1})
        self.assertIsNone(self.github.read())
        with self.assertRaises(ValueError):
            self.github.read()

    def test_the_text_check_sees_the_real_command(self):
        deny = {"hookSpecificOutput": {"permissionDecisionReason": "no"}}
        self.answers = ["", json.dumps(deny)]
        self.github.check_text("fix: it's $HOME", Path("/a b/pr.md"))
        command = json.loads(self.calls[0][1]["body"])["tool_input"]["command"]
        self.assertEqual(
            worker.shlex.split(command),
            self.github.create("fix: it's $HOME", Path("/a b/pr.md")),
        )
        with self.assertRaisesRegex(ValueError, "PR text refused: no"):
            self.github.check_text("t", Path("f"))

    def test_the_push_keeps_its_gate_and_names_one_branch(self):
        self.answers = [""]
        with patch.dict("os.environ"):
            worker.os.environ.pop("CLAUDECODE", None)
            self.github.push("a" * 40)
        args, options = self.calls[0]
        self.assertEqual(args[-1], "a" * 40 + ":refs/heads/fix/input")
        self.assertIn("core.hooksPath=/dev/null", args)
        self.assertEqual(options["env"]["CLAUDECODE"], "1")
        self.assertFalse([a for a in args if "force" in a or a == "--no-verify"])

    def test_the_only_pr_command_opens_a_draft(self):
        command = self.github.create("t", Path("f"))
        self.assertEqual(command[:3], ["gh", "pr", "create"])
        self.assertIn("--draft", command)

    def test_a_new_pr_is_looked_up_until_github_lists_it(self):
        self.addCleanup(setattr, worker.time, "sleep", time.sleep)
        waits = []
        worker.time.sleep = waits.append
        own = json.dumps([{"number": 1, "isCrossRepository": False}])
        self.answers = ["", "[]", own]
        self.github.publish("t", Path("f"))
        self.assertEqual((len(self.calls), len(waits)), (3, 1))
        self.assertIn("--state", self.calls[1][0])
        self.assertIn("all", self.calls[1][0])
        self.answers = [json.dumps({"number": 9})]
        self.assertEqual(self.github.read(9), {"number": 9})


class Tail(unittest.TestCase):
    def test_an_error_always_says_something(self):
        def error(**output):
            return subprocess.CalledProcessError(1, "x", **output)

        self.assertEqual(worker.tail(error(stderr=b"a\n b")), "a b")
        self.assertEqual(worker.tail(error(output="out")), "out")
        self.assertEqual(worker.tail(OSError()), "OSError")


class Readiness(unittest.TestCase):
    """The real look before a pass, with a tool folder and a home of its own."""

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.bin, self.state = self.home / "bin", self.home / "state"
        self.state.mkdir()
        self.bin.mkdir()
        for tool in worker.TOOLS:
            self.tool(tool)
        self.store = self.home / "Library/Application Support/Solo/packages/sdlc"
        (self.store / prep.BUILD).mkdir(parents=True)
        (self.store / "current").write_text(prep.BUILD + "\n")
        (self.store / prep.BUILD / "record.json").write_text("{}")
        changed = patch.dict("os.environ", HOME=str(self.home), PATH=str(self.bin))
        changed.start()
        self.addCleanup(changed.stop)

    def tool(self, name, script="exit 0"):
        (self.bin / name).write_text("#!/bin/sh\n" + script + "\n")
        (self.bin / name).chmod(0o755)

    def look(self, run="/usr/bin/true", **extra):
        rules = {"checks": {"a": {"run": [run]}}} | extra
        return worker.readiness(
            {"sdlc": prep.BUILD, "repositories": {"demo/app": rules}}, self.state
        )

    def test_ready(self):
        self.assertIsNone(self.look(install=["/usr/bin/true"]))

    def test_each_missing_thing_is_named(self):
        self.assertIn("missing no-such-tool", self.look("no-such-tool"))
        self.assertIn("missing no-such-tool", self.look(install=["no-such-tool"]))
        self.tool("codex", "exit 1")
        self.assertEqual(self.look(), "Codex is signed out")
        self.tool("gh", '[ "$1" = auth ]')
        self.assertIn("GitHub is signed out", self.look())
        self.tool("gh")
        self.tool("codex")
        (self.bin / "gh").unlink()
        self.assertEqual(self.look(), "missing gh")
        self.tool("gh")
        (self.store / prep.BUILD / "record.json").unlink()
        self.assertIn("is not the build installed", self.look())
        (self.store / prep.BUILD / "record.json").write_text("{}")
        (self.store / "current").write_text("b" * 64)
        self.assertIn("is not the build installed", self.look())
        (self.store / "current").unlink()
        self.assertIn("is not the build installed", self.look())

    def test_a_sandbox_that_does_not_start(self):
        with patch.object(worker.check_runner, "contained", lambda *a: (71, "denied")):
            self.assertIn("sandbox does not start: denied", self.look())


if __name__ == "__main__":
    unittest.main()
