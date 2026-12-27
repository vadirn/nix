"""The worker with a stand-in for GitHub, the Trinket client, the reviewer and the check run."""

import json
import subprocess
import sys
import time
import unittest
from pathlib import Path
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

    def push(self):
        if self.refuse_push:
            raise subprocess.CalledProcessError(1, "git", stderr=self.refuse_push)
        self.pushed += 1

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
        self.blocked = False
        self.person("please open a draft")

    def person(self, text, session="s", client="claude"):
        time.sleep(0.002)
        deliver.record_prompt(
            client, {"session_id": session, "prompt": text}, self.state
        )

    def check(self, checkout, revision, entry, install, key, state):
        self.checked.append(key)
        if self.die:
            raise KeyboardInterrupt
        return self.check_passes, {"id": key, "summary": "ran", "status": "passed"}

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
            RULES,
            state=self.state,
            inbox=self.inbox,
            github=self.github,
            review=self.review,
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
        self.assertIn("The draft is open and reviewed", job["outcome"])
        self.assertIsNone(job["attention"])
        self.assertEqual((self.github.created, self.github.pushed), (1, 1))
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
            ({"action": "merge"}, "Refused"),
        ):
            answer = self.ask(**changes)
            self.assertFalse(answer["accepted"], changes)
            self.assertIn(reason, answer["answer"])
        (self.inbox / "broken.json").write_text("{")
        self.go()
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
        self.assertEqual(self.claims(), [])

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
        self.assertIn("reviewed", self.job()["outcome"])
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

    # Refusals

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
            db.execute("UPDATE delivery_job SET attention='the base moved'")
            self.assertIn("the base moved", next(draft_rows(db))["gaps"])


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
        self.github.push()
        args, options = self.calls[0]
        self.assertEqual(args[-1], "refs/heads/fix/input:refs/heads/fix/input")
        self.assertEqual(options["env"]["CLAUDECODE"], "1")
        self.assertFalse([a for a in args if "force" in a or a == "--no-verify"])


if __name__ == "__main__":
    unittest.main()
