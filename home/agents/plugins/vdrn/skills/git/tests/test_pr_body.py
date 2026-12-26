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


if __name__ == "__main__":
    unittest.main()
