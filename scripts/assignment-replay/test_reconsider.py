"""End a chat before the checks start. Only its private lessons should reach the design pass."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "home/agents/scripts"))
import reconsider
import test_worker
from delivery_guard import Host, draft_rows, write

NOTES = {
    "surprise": "The legacy sentinel is also a valid name.",
    "discarded": "Case folding loses spelling.",
    "assumption": "Empty names can arrive twice.",
}
ANSWER = {
    "decision": "Keep",
    "rule": "Absence differs from a name.",
    "alternative": "Use a separate missing value.",
    "comparison": "The empty input check would still pass.",
    "next_case": "Try a literal sentinel.",
    "new_insight": "Distinguish missing input at the caller.",
}


class Advice(unittest.TestCase):
    def setUp(self):
        self.w = w = test_worker.Work()
        w.setUp()
        self.addCleanup(w.doCleanups)
        self.calls = []
        self.observations = []
        self.verdict = "clear"
        self.evidence = "Supported"
        invoke = w.invoke

        def instrument(op, *args, body=None):
            response = invoke(op, *args, body=body)
            for item in response.get("artifacts", []):
                if item["kind"] == "preparation":
                    packet = json.loads(item["body"])
                    packet["evidence"] = [
                        {
                            "condition": test_worker.prep.CONDITION,
                            "verdict": self.evidence,
                            "summary": "An empty name passed.",
                        }
                    ]
                    item["body"] = json.dumps(packet)
                if item["kind"] == "review":
                    item["body"] = json.dumps(
                        json.loads(item["body"])
                        | {"reviewer": self.verdict, "observations": self.observations}
                    )
            return response

        def compare(checkout, packet, review, lessons):
            self.assertIsNotNone(w.job()["outcome"])
            self.assertEqual(w.reviews, [w.c.head])
            self.assertEqual(lessons, NOTES)
            self.assertEqual(packet["revision"]["head"], w.c.head)
            self.assertEqual(review["binding"]["revision"], packet["revision"])
            self.calls.append(review["reviewer"])
            return ANSWER

        w.invoke, w.compare = instrument, compare

    def feed(self):
        with write(self.w.path) as db:
            return next(draft_rows(db))

    def test_closed_chat_replay_and_private_inputs(self):
        w = self.w
        w.path = Host.desktop(w.c.root).path
        w.problem = "offline"
        request = w.request(lessons=NOTES)
        self.assertTrue(w.ask(request)["accepted"])
        self.assertEqual(self.calls, [])
        w.problem = None
        w.go()
        w.go()
        w.ask(request)
        self.assertEqual(self.calls, ["clear"])
        self.assertEqual((w.github.created, len(w.reviews)), (1, 1))
        row = self.feed()
        self.assertEqual(row["advice"], reconsider.lines(ANSWER))
        self.assertEqual(
            json.loads(w.path.with_suffix(".json").read_text())["drafts"], [row]
        )
        self.assertEqual((row["issues"], row["gaps"]), ([], []))
        for note in NOTES.values():
            self.assertNotIn(note, str([row, w.github.pr, w.engine.jobs, w.job()]))
        with write(w.path) as db:
            db.execute("UPDATE reconsideration SET binding='{}'")
        self.assertNotIn("advice", self.feed())

    def test_codex_findings_keep_their_verdict(self):
        self.verdict = "findings"
        self.w.person("draft", "codex-chat", "codex")
        self.w.ask(client="codex", session="codex-chat", lessons=NOTES)
        self.assertEqual(self.calls, ["findings"])
        self.assertEqual(self.feed()["reviewer"], "findings")

    def test_gap_never_starts_advice(self):
        self.verdict = "gap"
        self.w.ask(lessons=NOTES)
        self.assertEqual(self.calls, [])
        self.assertIn("incomplete", self.feed()["advice"][0])

    def test_unverified_never_starts_advice(self):
        self.evidence = "Unverified"
        self.w.ask(lessons=NOTES)
        self.assertEqual(self.calls, [])

    def test_blocked_preparation_cannot_start_advice(self):
        self.w.blocked = True
        self.w.ask(lessons=NOTES)
        self.assertEqual((self.w.github.created, self.calls), (0, []))

    def test_old_handoff_is_unchanged(self):
        self.w.ask()
        self.assertEqual(self.calls, [])
        self.assertNotIn("advice", self.feed())

    def test_bad_lessons_are_discarded_without_blocking_delivery(self):
        for bad in (
            [],
            {},
            NOTES | {"surprise": "x" * 601},
            NOTES | {"assumption": "one\ntwo"},
            NOTES | {"action": "publish"},
        ):
            self.assertIsNone(reconsider.handoff(bad))
        self.assertTrue(self.w.ask(lessons=bad)["accepted"])
        self.assertIsNone(
            json.loads(self.w.rows("SELECT lessons FROM reconsideration")[0]["lessons"])
        )
        self.assertEqual(self.calls, [])
        self.assertIn("three short lessons", self.feed()["advice"][0])
        self.assertEqual(self.feed()["gaps"], [])

    def test_cancel_while_waiting_discards_late_advice(self):
        w = self.w

        def cancel(*args):
            Host(w.path).cancel(w.job()["ref"])
            return ANSWER

        w.compare = cancel
        w.ask(lessons=NOTES)
        self.assertEqual(self.feed()["phase"], "cancelled")
        self.assertNotIn("advice", self.feed())
        self.assertIsNone(w.rows("SELECT result FROM reconsideration")[0]["result"])

    def test_parent_moves_during_comparison(self):
        def move(*args):
            self.w.github.pr["baseRefOid"] = "f" * 40
            return ANSWER

        self.w.compare = move
        self.w.ask(lessons=NOTES)
        self.assertNotIn("Recommendation", str(self.feed()["advice"]))
        self.assertEqual(len(self.w.reviews), 1)

    def test_review_survives_restart_before_comparison_and_a_changed_tip(self):
        w = self.w
        with (
            patch.object(
                test_worker.worker.Worker,
                "reconsider_drafts",
                side_effect=KeyboardInterrupt,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            w.ask(lessons=NOTES)
        self.assertEqual(w.reviews, [w.c.head])
        self.assertEqual(self.feed()["advice"], ["Comparison pending."])
        w.github.pr["headRefOid"] = "a" * 40
        w.go()
        self.assertEqual(self.calls, [])
        self.assertEqual(w.reviews, [w.c.head])
        self.assertNotIn("Recommendation", str(self.feed()["advice"]))

    def test_review_survives_restart_before_comparison(self):
        w = self.w
        with (
            patch.object(
                test_worker.worker.Worker,
                "reconsider_drafts",
                side_effect=KeyboardInterrupt,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            w.ask(lessons=NOTES)
        w.go()
        self.assertEqual((self.calls, w.reviews), (["clear"], [w.c.head]))
        self.assertEqual(self.feed()["advice"], reconsider.lines(ANSWER))

    def test_crash_after_reservation_cannot_repeat_either_agent(self):
        self.w.compare = lambda *args: self.calls.append("started") or self.crash()
        with self.assertRaises(KeyboardInterrupt):
            self.w.ask(lessons=NOTES)
        self.w.go()
        self.w.go()
        self.assertEqual((self.calls, len(self.w.reviews)), (["started"], 1))
        self.assertIn("interrupted", self.feed()["advice"][0])
        self.assertIsNone(self.w.job()["attention"])

    def crash(self):
        raise KeyboardInterrupt

    def test_timeout_does_not_change_delivery(self):
        def timeout(*args):
            raise subprocess.TimeoutExpired("codex", 120)

        self.w.compare = timeout
        self.w.ask(lessons=NOTES)
        self.assertIn("unavailable", self.feed()["advice"][0])
        self.assertEqual(self.feed()["gaps"], [])
        self.assertEqual(self.feed()["reviewer"], "clear")
        self.assertIsNone(self.w.job()["attention"])

    def test_model_receives_only_pinned_inputs_via_stdin(self):
        w = self.w
        w.compare = reconsider.compare
        self.verdict = "findings"
        self.observations = [
            {"id": "guide/1/0", "kind": "question", "text": "Empty twice?"},
            {"id": "codex/2/0", "kind": "hypothesis", "text": "Constant fallback."},
        ]

        def check(_checkout, _rev, _entry, _install, key, _state):
            return True, {
                "id": key,
                "summary": "Two passed.",
                "proof": [{"test": "different previous"}],
            }

        w.check = check
        run = subprocess.run

        def command(args, **kwargs):
            if args[0] != "codex":
                return run(args, **kwargs)
            self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
            self.assertIn("shell_tool", args)
            self.assertNotIn("review", args)
            self.assertNotIn(NOTES["discarded"], str(args))
            data = json.loads(kwargs["input"])
            self.assertNotIn("unrelated", data["diff"])
            self.assertIn("name.py", data["diff"])
            self.assertEqual(data["lessons"], NOTES)
            self.assertEqual(data["review"]["reviewer"], "findings")
            self.assertEqual(data["guide_questions"], ["Empty twice?"])
            self.assertEqual(data["review"]["findings"], ["Constant fallback."])
            self.assertEqual(
                data["checks"][0]["proofs"][0]["test"], "different previous"
            )
            self.assertEqual(
                data["verification"][0]["summary"], "An empty name passed."
            )
            Path(args[args.index("-o") + 1]).write_text(json.dumps(ANSWER))
            return subprocess.CompletedProcess(args, 0)

        with patch.object(subprocess, "run", command):
            w.ask(lessons=NOTES)
        self.assertEqual(self.feed()["advice"], reconsider.lines(ANSWER))

    def test_malformed_model_output_cannot_add_actions(self):
        for value in [
            None,
            {},
            ANSWER | {"decision": "Merge"},
            ANSWER | {"edit": True},
            ANSWER | {"rule": ""},
        ]:
            with self.assertRaises(ValueError):
                reconsider.lines(value)
