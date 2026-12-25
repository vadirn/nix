import json
import subprocess
import unittest
from itertools import pairwise
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
REFERENCE = (SKILL / "references/github-rest.md").read_text()


class GitHubRestTests(unittest.TestCase):
    def test_create_preserves_branch_names(self):
        command = REFERENCE.split("`gh pr create --draft`")[1].split("`")[1]
        command = command.replace("<repo>", "owner/project").replace(
            "<artifact_dir>", "my dir"
        )
        branch, base = "feat/a&b", "fix/o'brien&c"
        # Make unquoted expansions split even on a legal branch name.
        stub = 'IFS=/\ngh() { printf "%s\\n" "$@"; }\n'
        args = subprocess.check_output(
            ["bash", "-c", stub + command],
            env={"branch": branch, "base": base},
            text=True,
        ).splitlines()
        raw = [value for flag, value in pairwise(args) if flag == "-f"]
        self.assertIn(f"head={branch}", raw)
        self.assertIn(f"base={base}", raw)
        self.assertIn("body=@my dir/pr.md", args)
        self.assertIn("draft=true", args)

    def test_decisions_across_pages(self):
        command = REFERENCE.split("```bash\n")[1].split("```")[0]
        command = command.replace("<repo>", "owner/project").replace("<n>", "42")

        alice = {"id": 10, "login": "alice"}
        bob = {"id": 20, "login": "bob"}
        renamed = {"id": 20, "login": "robert"}
        pages = [
            [
                {"user": alice, "state": "CHANGES_REQUESTED"},
                {"user": bob, "state": "CHANGES_REQUESTED"},
            ],
            [
                {"user": alice, "state": "COMMENTED"},
                {"user": renamed, "state": "APPROVED"},
                {"user": {"login": "cam"}, "state": "DISMISSED"},
                {"id": 1, "state": "APPROVED", "user": None},
            ],
            [
                {"user": renamed, "state": "PENDING"},
                {"user": {"login": "dan"}, "state": "COMMENTED"},
                {"id": 2, "state": "CHANGES_REQUESTED", "user": None},
            ],
        ]
        stub = """gh() {
            [[ "$*" == "api --paginate --slurp repos/owner/project/pulls/42/reviews" ]] &&
                cat
        }
        """
        output = subprocess.check_output(
            ["bash", "-c", stub + command],
            input=json.dumps(pages),
            text=True,
        )
        self.assertCountEqual(
            json.loads(output),
            [
                {"reviewer": "alice", "state": "CHANGES_REQUESTED"},
                {"reviewer": "robert", "state": "APPROVED"},
                {"reviewer": None, "state": "APPROVED"},
                {"reviewer": None, "state": "CHANGES_REQUESTED"},
            ],
        )
        failed = subprocess.run(
            ["bash", "-c", "gh() { return 1; }\n" + command], check=False
        )
        self.assertNotEqual(failed.returncode, 0)


if __name__ == "__main__":
    unittest.main()
