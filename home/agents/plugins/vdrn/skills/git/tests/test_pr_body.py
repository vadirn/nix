import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

CLI = Path(__file__).resolve().parents[1] / "pr-body.py"
URL = "https://github.com/acme/harbor/pull/7"
DESC = "## 🌱 What does this PR do?\n\nShow errors.\n\n### Check\n\nTry it."
GUIDE = "<!-- guide: aaaaaaaaaaaa -->\n## Guide\n\n<!-- part: a.ts -->\n### 1. Show errors\n\nWhy.\n<!-- /part -->\n<!-- /guide -->"
VERIFY = "## Verification\n<!-- verify: tip aaaaaaaaaaaa -->\n\nPassed."
END = "\n<!-- /verify -->"
HUMAN = "A note from the reviewer.  \n\n## Later\n\nKeep this."
BODY = "\n\n".join([DESC, GUIDE, VERIFY + END, HUMAN]) + "\n"


class BodyTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pr = {
            "url": URL,
            "state": "OPEN",
            "title": "fix: show errors",
            "headRefOid": "a" * 40,
            "body": BODY,
        }
        self.write("before", json.dumps(self.pr))
        self.write("guide", GUIDE)
        self.write("verify", VERIFY)

    def write(self, name, value):
        path = self.root / name
        path.write_bytes(value.encode())
        return path

    def call(self, *args, ok=True):
        result = subprocess.run(
            [sys.executable, CLI, *args],
            cwd=self.root,
            check=False,
            env={**os.environ, "PATH": str(self.root)},
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result

    def edit(self, body, *args, ok=True):
        self.write("before", json.dumps({**self.pr, "body": body}))
        out = self.root / "proposed"
        self.call("compose", "--snapshot", "before", *args, "--out", out, ok=ok)
        self.assertEqual(out.exists(), ok)
        if ok:
            result = out.read_bytes().decode()
            out.unlink()
            return result

    def refusal(self, body, *args):
        self.write("before", json.dumps({**self.pr, "body": body}))
        out = self.root / "refused"
        result = self.call(
            "compose", "--snapshot", "before", *args, "--out", out, ok=False
        )
        self.assertFalse(out.exists())
        return result.stderr

    def test_create_then_refresh_both_sections(self):
        self.write("description", DESC)
        opts = ["--guide", "guide", "--verification", "verify"]
        self.call("compose", "--description", "description", *opts, "--out", "new")
        actual = (self.root / "new").read_text()
        self.assertEqual(actual, "\n\n".join([DESC, GUIDE, VERIFY + END]) + "\n")
        self.assertEqual(self.edit(actual, *opts), actual)

    def test_targeted_edits_in_either_order(self):
        self.write("old", "Show errors.")
        self.write("new", "Explain errors.")
        self.write("guide", GUIDE.replace("Why.", "Reason."))
        self.write("verify", VERIFY.replace("Passed.", "Unverified."))
        for nl in ["\n", "\r\n"]:
            for order in [(GUIDE, VERIFY + END), (VERIFY + END, GUIDE)]:
                body = "\n\n".join((DESC, *order, HUMAN)).replace("\n", nl)
                self.assertEqual(
                    self.edit(body, "--replace", "old", "new"),
                    body.replace("Show errors.", "Explain errors."),
                )
                for flag, file, old, new in [
                    ("--guide", "guide", "Why.", "Reason."),
                    ("--verification", "verify", "Passed.", "Unverified."),
                ]:
                    updated = self.edit(body, flag, file)
                    self.assertEqual(updated, body.replace(old, new))
                    self.assertEqual(self.edit(updated, flag, file), updated)

    def test_legacy_verification_needs_the_exact_previous_section(self):
        legacy = BODY.replace(END, "")
        self.edit(legacy, "--verification", "verify", ok=False)
        self.write("prior", VERIFY)
        self.write("verify", VERIFY.replace("Passed.", "Open."))
        args = ["--verification", "verify", "--previous-verification", "prior"]
        self.assertEqual(self.edit(legacy, *args), BODY.replace("Passed.", "Open."))
        self.edit(legacy.replace("Passed.", "Changed."), *args, ok=False)

    def test_ambiguous_marks_and_overlapping_edits_stop(self):
        for ambiguous in [
            BODY + "\n" + GUIDE,
            BODY + "\n" + VERIFY,
            BODY.replace("<!-- /guide -->", ""),
            BODY.replace(VERIFY, ""),
            BODY.replace("## Verification", "## Other"),
        ]:
            self.edit(ambiguous, ok=False)
        self.write("new", "Updated.")
        for old in ["Passed.", "Why.", "not present", "## ", ""]:
            self.write("old", old)
            self.edit(BODY, "--replace", "old", "new", ok=False)

    def test_conflict_blocks_the_gh_edit_and_preserves_files(self):
        self.write(
            "gh",
            '#!/bin/sh\nif [ "$2" = view ]; then /bin/cat fresh; else echo edit >> writes; exit 1; fi\n',
        ).chmod(0o700)
        self.write("proposal", BODY)
        command = '"$PYTHON" "$CLI" check before "$URL" && gh pr edit "$URL" --body-file proposal'

        def send():
            return subprocess.run(
                ["/bin/sh", "-c", command],
                cwd=self.root,
                check=False,
                capture_output=True,
                env={
                    "PATH": str(self.root),
                    "PYTHON": sys.executable,
                    "CLI": str(CLI),
                    "URL": URL,
                },
            )

        for key, value in [
            ("title", "Different"),
            ("body", BODY + "edit"),
            ("headRefOid", "b" * 40),
            ("state", "CLOSED"),
            ("url", URL + "0"),
        ]:
            self.write("fresh", json.dumps({**self.pr, key: value}))
            self.assertNotEqual(send().returncode, 0)
            self.assertFalse((self.root / "writes").exists())
        self.write("fresh", json.dumps(self.pr))
        self.assertNotEqual(send().returncode, 0)
        self.assertEqual((self.root / "writes").read_text(), "edit\n")
        self.call("compose", "--snapshot", "before", "--out", "proposal", ok=False)
        self.assertEqual((self.root / "proposal").read_text(), BODY)
        self.assertEqual(json.loads((self.root / "before").read_text()), self.pr)

    def test_marks_inside_a_code_fence_stop(self):
        for fence in ("```", "~~~~"):
            for flag, file, block in [
                ("--verification", "verify", VERIFY + END),
                ("--guide", "guide", GUIDE),
            ]:
                example = f"{DESC}\n\n{fence}md\n{block}\n{fence}\n"
                self.assertIn("code fence", self.refusal(example, flag, file))
                self.assertIn("code fence", self.refusal(example.rstrip("\n`~")))
        closed = f"{DESC}\n\n```sh\nls\n```\n\n{VERIFY + END}\n"
        self.assertEqual(self.edit(closed, "--verification", "verify"), closed)

    def test_code_in_lists_quotes_and_comments_is_paired(self):
        for before in (
            "- ```sh\n  ls\n  ```",
            "1. Run it:\n\n    ```sh\n    ls\n    ```",
            "> ```sh\n> ls\n> ```",
            "<!--\n```\n-->",
            "````md\n```\n````",
        ):
            with self.subTest(before=before):
                real = f"{before}\n\n{BODY}"
                self.assertEqual(self.edit(real, "--guide", "guide"), real)
                example = f"{before}\n\n```\n{GUIDE}\n```\n"
                self.assertIn("code fence", self.refusal(example, "--guide", "guide"))

    def test_headings_inside_fenced_evidence_belong_to_it(self):
        evidence = "\n\n```sh\n# list the files\n## Guide\n## Verification\nls\n```"
        self.write("verify", VERIFY + evidence)
        updated = self.edit(BODY, "--verification", "verify")
        self.assertEqual(updated, BODY.replace(VERIFY, VERIFY + evidence))
        self.assertEqual(self.edit(updated, "--verification", "verify"), updated)
        self.write("verify", VERIFY)
        self.assertEqual(self.edit(updated, "--verification", "verify"), BODY)
        outside = BODY.replace(END, "\n\n## Mine\n" + END)
        self.assertIn("end mark", self.refusal(outside, "--verification", "verify"))

    def test_lines_dropped_from_a_section_are_reported(self):
        for flag, file, old in [
            ("--verification", "verify", "Passed."),
            ("--guide", "guide", "Why."),
        ]:
            body = BODY.replace(old, old + "\n\nA PERSON WROTE THIS")
            self.write("before", json.dumps({**self.pr, "body": body}))
            out = self.root / ("out-" + file)
            result = self.call(
                "compose", "--snapshot", "before", flag, file, "--out", out
            )
            self.assertEqual(out.read_text(), BODY)
            self.assertIn("A PERSON WROTE THIS", result.stderr)
            self.assertNotIn(old, result.stderr)

    def test_repeated_lines_and_comments_are_reported(self):
        note = "<!-- verify by hand before merge -->"
        old = VERIFY + "\n\n- ok\n\n### Load\n\n- ok\n\n" + note
        self.write("before", json.dumps({**self.pr, "body": BODY.replace(VERIFY, old)}))
        self.write("verify", VERIFY + "\n\n- ok")
        args = ["--snapshot", "before", "--verification", "verify", "--out", "out"]
        self.assertEqual(
            self.call("compose", *args).stderr.splitlines(),
            ["Removed from verification:", "### Load", "- ok", note],
        )

    def test_rest_answers_only_a_graphql_refusal(self):
        rest = {
            "html_url": URL,
            "state": "open",
            "title": self.pr["title"],
            "head": {"sha": self.pr["headRefOid"]},
            "body": BODY,
        }
        self.write("rest", json.dumps(rest))
        self.call("compose", "--snapshot", "rest", "--out", "same")
        self.assertEqual((self.root / "same").read_text(), BODY)
        self.write("closed", json.dumps(rest | {"state": "closed"}))
        self.call("compose", "--snapshot", "closed", "--out", "none", ok=False)
        script = """#!/bin/sh
if [ "$1" = api ]; then echo "$2" > path; /bin/cat fresh; else echo '%s' >&2; exit 1; fi
"""
        self.write(
            "gh", script % "GitHub GraphQL is not available from Claude Code sessions"
        ).chmod(0o700)
        for before in ("before", "rest"):
            self.write("fresh", json.dumps(rest))
            self.call("check", before, URL)
            self.assertEqual(
                (self.root / "path").read_text().strip(), "repos/acme/harbor/pulls/7"
            )
            self.write("fresh", json.dumps(rest | {"body": BODY + "edit"}))
            self.call("check", before, URL, ok=False)
        self.write("fresh", json.dumps(rest))
        (self.root / "path").unlink()
        self.write("gh", script % "HTTP 401: Bad credentials").chmod(0o700)
        self.assertIn("401", self.call("check", "before", URL, ok=False).stderr)
        self.assertFalse((self.root / "path").exists())

    def test_each_refusal_names_its_reason(self):
        self.write("new", "Updated.")
        self.write("short", GUIDE.replace("<!-- part: a.ts -->\n", ""))
        self.write("loose", "Intro\n\n" + VERIFY)
        self.write("prior", VERIFY)
        self.write("changed", VERIFY.replace("Passed.", "Changed."))
        self.write("half", VERIFY[:-3])
        legacy = BODY.replace(END, "")
        verify = ("--verification", "verify")
        previous = (*verify, "--previous-verification")
        cases = [
            (BODY + "\n## Guide\n", (), "Ambiguous Guide heading"),
            (BODY + "\n<!-- verify: soon", (), "Ambiguous verification marks"),
            (BODY + "\n## Verification\n", (), "Ambiguous Verification heading"),
            (GUIDE.replace("Why.", VERIFY + END), (), "overlap"),
            (BODY, ("--guide", "short"), "complete guide"),
            (BODY, ("--verification", "loose"), "complete verification"),
            (legacy, verify, "Legacy verification"),
            (legacy, (*previous, "changed"), "differs from the PR"),
            (legacy, (*previous, "half"), "mid-line"),
            (DESC, (*previous, "prior"), "existing verification"),
        ]
        for body, args, reason in cases:
            with self.subTest(reason=reason):
                self.assertIn(reason, self.refusal(body, *args))
        for old, body, reason in [
            ("Passed.", BODY, "crosses a protected"),
            ("## Later", legacy, "changed a protected"),
        ]:
            self.write("old", old)
            self.assertIn(reason, self.refusal(body, "--replace", "old", "new"))
        self.assertIn(
            "differs", self.call("check", "before", URL + "0", ok=False).stderr
        )
        for broken in ({"state": "CLOSED"}, {"title": None}):
            self.write("before", json.dumps(self.pr | broken))
            result = self.call(
                "compose", "--snapshot", "before", "--out", "x", ok=False
            )
            self.assertIn("open pull request", result.stderr)

    def test_the_limit_counts_characters(self):
        for size, ok in [(65536, True), (65537, False)]:
            self.write("description", "ж" * size)
            out = f"out-{size}"
            self.call("compose", "--description", "description", "--out", out, ok=ok)
            self.assertEqual((self.root / out).exists(), ok)


if __name__ == "__main__":
    unittest.main()
