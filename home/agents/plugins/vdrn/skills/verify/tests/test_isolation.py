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

    def test_case_variant_matches_only_on_case_insensitive_volumes(self):
        variant = self.checkout.with_name("LIVE REPO")
        (variant / ".git").mkdir(parents=True, exist_ok=True)
        (self.copy / "link").symlink_to(variant / ".git")
        self.assertEqual(self.scan().returncode != 0, variant.samefile(self.checkout))

    def test_checkout_name_ending_in_newline(self):
        self.checkout = self.checkout.with_name("live repo\n")
        subprocess.run(["git", "init", "-q", self.checkout], check=True)
        (self.copy / "link").symlink_to(self.checkout / ".git")
        self.assertNotEqual(self.scan().returncode, 0)

    def test_failed_scan_is_not_a_clean_copy(self):
        for name in ("git", "find"):
            with self.subTest(tool=name):
                tool = self.tools / name
                target = tool.readlink()
                tool.unlink()
                self.assertNotEqual(self.scan().returncode, 0)
                tool.symlink_to(target)

    def test_unresolvable_link_stops_the_scan(self):
        link = self.copy / "loop"
        link.symlink_to(link)
        self.assertNotEqual(self.scan().returncode, 0)


if __name__ == "__main__":
    unittest.main()
