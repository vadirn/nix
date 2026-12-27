import json
import os
import subprocess
import sys
import unittest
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
        self.record("new", now=100 + deliver.KEEP + 1)
        self.assertIsNone(deliver.latest_prompt("claude", "s", 101, self.state))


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
            ("-c", "user.name=F", "-c", "user.email=f@example.org")
            + ("-c", "commit.gpgsign=false", "commit", "-qm", "chore: add a fixture"),
            ("update-ref", "refs/remotes/origin/main", "HEAD"),
        ):
            subprocess.run(
                ["git", "-c", "core.hooksPath=/dev/null", *args], cwd=nix, check=True
            )
        policy.write_text("an unmerged edit")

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

    def test_outside_a_chat_and_with_a_broken_event(self):
        outside = self.start("retry", "x")
        self.assertIn("from a Claude Code or Codex chat", outside.communicate()[0])
        broken = self.start("prompt", "claude")
        self.assertEqual(broken.communicate("{")[0], "")
        self.assertEqual(broken.returncode, 0)


if __name__ == "__main__":
    unittest.main()
