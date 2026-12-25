import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SKILL = (Path(__file__).resolve().parents[1] / "SKILL.md").read_text()
SCAN = SKILL.split("### Throwaway copy")[1].split("```bash\n")[2].split("```")[0]


class IsolationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.checkout = root / "live repo"
        subprocess.run(["git", "init", "-q", self.checkout], check=True)
        self.copy = root / "live repo copy"
        self.copy.mkdir()
        self.tools = root / "bin"
        self.tools.mkdir()
        for name in ("git", "realpath", "find"):
            (self.tools / name).symlink_to(shutil.which(name))

    def scan(self):
        return subprocess.run(
            ["/bin/bash", "-c", SCAN],
            cwd=self.checkout,
            env={"PATH": str(self.tools), "dir": str(self.copy)},
            check=False,
            capture_output=True,
            text=True,
        )

    def test_links_without_fd(self):
        link = self.copy / ".hidden link"
        link.symlink_to(self.copy / "local")
        (self.copy / "local").touch()
        self.assertEqual(self.scan().returncode, 0)
        for path in (self.checkout, self.checkout / ".git"):
            link.unlink()
            link.symlink_to(path)
            result = self.scan()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(link.name, result.stderr)

    def test_failed_scan_is_not_a_clean_copy(self):
        (self.tools / "find").unlink()
        self.assertNotEqual(self.scan().returncode, 0)

    def test_failed_checkout_lookup_stops_before_testing(self):
        for name in ("git", "realpath"):
            with self.subTest(tool=name):
                tool = self.tools / name
                target = tool.readlink()
                tool.unlink()
                tool.write_text("#!/bin/sh\npwd\nexit 1\n")
                tool.chmod(0o755)
                self.assertNotEqual(self.scan().returncode, 0)
                tool.unlink()
                tool.symlink_to(target)

    def test_unresolvable_link_stops_the_scan(self):
        link = self.copy / "loop"
        link.symlink_to(link)
        self.assertNotEqual(self.scan().returncode, 0)


if __name__ == "__main__":
    unittest.main()
