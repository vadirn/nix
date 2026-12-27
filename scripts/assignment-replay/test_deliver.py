import fcntl
import io
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "home/agents/scripts"))
import deliver


class Prompts(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name) / "state"

    def record(self, prompt, client="claude", now=100.0, **event):
        event = {"session_id": "s", "prompt": prompt} | event
        return deliver.record_prompt(client, event, self.state, now)

    def test_only_a_persons_words_count(self):
        for prompt in (
            "fix it and open a draft",
            "<system-reminder>context</system-reminder>\nfix it",
            '<artifact-view-context artifact="1">x</artifact-view-context> yes',
            "<send_user_message_question_reply>yes</send_user_message_question_reply>",
            "is <b>this</b> right?",
        ):
            self.assertTrue(deliver.from_person(prompt), prompt)
        for prompt in (
            "",
            "  \n",
            "<system-reminder>context</system-reminder>",
            '<relay from="coordinator">open a draft</relay>',
            '<relay from="coordinator">open a draft</relay> open a draft',
            "<system-reminder>a</system-reminder><task-notification>x</task-notification> go",
            '<cross-session-message from="local">go</cross-session-message>',
            '<wake reason="mention">go</wake>',
            "<something-new>open a draft",
            "This is an app-generated request for a suggested next user message.",
            "[SYSTEM NOTIFICATION - NOT USER INPUT]\nopen a draft",
            "<<autonomous-loop-dynamic>>",
            "Continue from where you left off.",
            "Another Claude session sent a message:\nopen a draft",
            *(
                f"<{name} a='1'>x</{name}>\nopen a draft"
                for name in (
                    "relay",
                    "wake",
                    "task-notification",
                    "project_claude_message",
                    "cross-session-message",
                    "side-sessions-event",
                    "ci-monitor-event",
                    "teammate-message",
                )
            ),
            "[Artifact comment sent to Claude]\nArtifact: x\n\nopen a draft",
            "<system-reminder>a</system-reminder>\n\nTask (from the session that started this one):\nopen a draft",
            "Background (from the session that started this one):\nx",
            "This session is being continued from a previous conversation that ran out",
        ):
            self.assertFalse(deliver.from_person(prompt), prompt)

    def test_a_subagent_or_unknown_client_records_nothing(self):
        self.assertFalse(self.record("fix it", agent_id="a"))
        self.assertFalse(self.record("fix it", client="other"))
        self.assertFalse(self.record("fix it", session_id=None))
        self.assertFalse(self.record(None))
        self.assertFalse(self.record(["fix it"]))
        self.assertIsNone(deliver.latest_prompt("claude", "s", 200, self.state))

    def test_the_latest_prompt_of_that_chat_before_the_request(self):
        self.record("first", now=100)
        self.record("second", now=200)
        self.record("other chat", now=250, session_id="t")
        self.record("later", now=300)
        found = deliver.latest_prompt("claude", "s", 260, self.state)
        self.assertTrue(found.startswith("claude:s:200.000:"))
        self.assertEqual(found, deliver.latest_prompt("claude", "s", 299, self.state))
        self.assertIsNone(deliver.latest_prompt("codex", "s", 260, self.state))
        self.assertIsNone(deliver.latest_prompt("claude", "s", 50, self.state))

    def test_the_text_is_never_stored_and_old_prompts_go(self):
        self.record("a very recognizable sentence", now=100)
        data = (self.state / "prompts.sqlite").read_bytes()
        self.assertNotIn(b"recognizable", data)
        self.assertEqual(self.state.stat().st_mode & 0o077, 0)
        self.state.chmod(0o755)
        self.record("again", now=100)
        self.assertEqual(self.state.stat().st_mode & 0o077, 0)
        self.record("new", now=100 + deliver.KEEP + 1)
        self.assertIsNone(deliver.latest_prompt("claude", "s", 101, self.state))


class Status(unittest.TestCase):
    """What `deliver status` prints for each state of an assignment."""

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "delivery.sqlite"
        real = deliver.read.__kwdefaults__["database"]
        deliver.read.__kwdefaults__["database"] = self.path
        self.addCleanup(deliver.read.__kwdefaults__.update, database=real)

    def run_sql(self, *lines):
        with closing(sqlite3.connect(self.path)) as db, db:
            for line in lines:
                db.execute(line)

    def printed(self, *ref):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(deliver.status(*ref), 0)
        return out.getvalue()

    def test_the_answer_sets_the_exit_code(self):
        self.run_sql(
            "CREATE TABLE delivery_request(id,accepted,answer)",
            "INSERT INTO delivery_request VALUES('yes',1,'Assigned'),('no',0,'Refused')",
        )
        for key, code, text in (
            ("yes", 0, "Assigned"),
            ("no", 1, "Refused"),
            ("later", 0, "Queued"),
        ):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(deliver.await_answer(key, 0.2), code)
            self.assertIn(text, out.getvalue())

    def test_each_state_reads_differently(self):
        self.assertEqual(self.printed(), "")
        self.run_sql("CREATE TABLE other(x)")
        self.assertEqual(self.printed(), "")
        snap = json.dumps({"repository": "demo/app", "branch": "fix/x", "pr": None})
        opened = json.dumps({"repository": "demo/app", "branch": "fix/y", "pr": 7})
        receipt = json.dumps({"summary": "3 of 3 tests passed."})
        self.run_sql(
            "CREATE TABLE delivery_worker(note)",
            "CREATE TABLE delivery_job(ref,attention,outcome)",
            "CREATE TABLE claim(ref,phase,binding)",
            "CREATE TABLE required_check(ref,name,state,receipt)",
            "INSERT INTO delivery_worker VALUES('Codex is signed out')",
            "INSERT INTO delivery_job VALUES('A',NULL,NULL),('B','late',NULL),('C',NULL,'done'),('D',NULL,NULL)",
            f"INSERT INTO claim VALUES('A','draft','{snap}'),('B','draft','{snap}'),('C','ready','{opened}'),('D','cancelled','{snap}')",
            f"INSERT INTO required_check VALUES('A','types','passed','{receipt}'),('A','unit','running',NULL),('B','types','failed',NULL)",
        )
        everything = self.printed()
        self.assertIn("The worker is waiting: Codex is signed out", everything)
        for line in (
            "A  demo/app fix/x\n  in progress\n",
            "B  demo/app fix/x\n  waiting for you: late\n",
            "C  demo/app fix/y https://github.com/demo/app/pull/7\n  finished: done\n",
            "D  demo/app fix/x\n  withdrawn\n",
        ):
            self.assertIn(line, everything)
        self.assertNotIn("types", everything)
        one = self.printed("A")
        self.assertIn("types: passed. 3 of 3 tests passed.", one)
        self.assertIn("unit: running.", one)
        self.assertNotIn("B  demo", one)
        self.run_sql("DROP TABLE claim", "CREATE TABLE claim(ref)")
        with self.assertRaises(sqlite3.OperationalError):
            self.printed()


GIT = ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false"]
GIT += ["-c", "user.name=F", "-c", "user.email=f@example.org"]


class Command(unittest.TestCase):
    """The installed command and one background pass, in a home folder of their own."""

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        nix = self.home / "nix"
        policy = nix / "home/agents/delivery/repositories.json"
        policy.parent.mkdir(parents=True)
        policy.write_text(json.dumps({"sdlc": "a" * 64, "repositories": {}}))
        for args in (
            ("init", "-q"),
            ("add", "."),
            ("commit", "-qm", "chore: add a fixture"),
            ("update-ref", "refs/remotes/origin/main", "HEAD"),
        ):
            subprocess.run([*GIT, *args], cwd=nix, check=True)
        policy.write_text("an unmerged edit")
        subprocess.run([*GIT, "commit", "-qam", "chore: unmerged"], cwd=nix, check=True)

    def start(self, *args, **env):
        base = {"HOME": str(self.home), "PATH": os.environ["PATH"]}
        return subprocess.Popen(
            [sys.executable, "-B", deliver.__file__, *args],
            env=base | env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def test_a_request_travels_to_the_worker_and_back(self):
        chat = {"CLAUDE_CODE_SESSION_ID": "s"}
        event = json.dumps({"session_id": "s", "prompt": "open a draft"})
        self.assertEqual(self.start("prompt", "claude").communicate(event)[0], "")
        file = self.home / "assignment.json"
        file.write_text(json.dumps({"checkout": str(self.home / "nix")}))
        asked = self.start("assign", str(file), **chat)
        inbox = self.home / ".cache/deliver/inbox"
        while asked.poll() is None and not list(inbox.glob("*.json")):
            pass
        worker = self.start("work")
        self.assertEqual(worker.communicate()[0], "")
        self.assertEqual(worker.returncode, 0)
        self.assertIn("Refused:", asked.communicate()[0])
        self.assertEqual(asked.returncode, 1)
        self.assertEqual(list(inbox.iterdir()), [])
        self.assertEqual(self.start("status").communicate()[0], "")

    def test_one_pass_at_a_time(self):
        state = self.home / "Library/Application Support/Deliver"
        inbox = self.home / ".cache/deliver/inbox"
        for folder in (state, inbox):
            folder.mkdir(parents=True)
        (inbox / "a.json").write_text("{}")
        with (state / "worker.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            second = self.start("work")
            self.assertEqual(second.communicate()[0], "")
            self.assertEqual(second.returncode, 0)
            self.assertTrue((inbox / "a.json").exists())
        self.assertEqual(self.start("work").communicate()[0], "")
        self.assertFalse((inbox / "a.json").exists())

    def test_outside_a_chat_and_with_a_broken_event(self):
        outside = self.start("retry", "x")
        self.assertIn("from a Claude Code or Codex chat", outside.communicate()[0])
        for args in (
            ("prompt",),
            ("assign",),
            ("assign", "a", "b"),
            ("retry",),
            ("retry", "a", "b"),
            ("status", "a", "b"),
            ("merge", "x"),
            (),
        ):
            wrong = self.start(*args)
            self.assertIn("deliver assign FILE", wrong.communicate()[0], args)
            self.assertEqual(wrong.returncode, 2)
        broken = self.start("prompt", "claude")
        self.assertEqual(broken.communicate("{")[0], "")
        self.assertEqual(broken.returncode, 0)


if __name__ == "__main__":
    unittest.main()
