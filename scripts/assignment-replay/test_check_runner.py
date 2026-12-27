"""Real runs in the macOS sandbox, on a fixture whose test writes its own JUnit report."""

import json
import os
import shutil
import socket
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "home/agents/scripts"))
import check_runner as runner
import test_preparation as prep

SUITE = """import os, sys, socket, pathlib
sys.path.insert(0, os.getcwd())
from xml.sax.saxutils import quoteattr as q
from name import keep
cases = []
def case(name, call):
    try:
        call(); cases.append((name, None))
    except AssertionError as e: cases.append((name, ("AssertionError", str(e) or "assert")))
    except Exception as e: cases.append((name, (type(e).__name__, str(e))))
def empty(): assert keep("") == "old", "expected old"
def named(): assert keep("new") == "new"
def crash(): raise OSError("boom")
def denied(call):
    try: call()
    except OSError: return
    raise AssertionError("allowed")
case("empty", empty); case("named", named)
if os.path.exists("extra.py"): exec(open("extra.py").read())
body = "".join(f"<testcase classname='g' name={q(n)}>" + (f"<failure type={q(f[0])} message={q(f[1])}/>" if f else "") + "</testcase>" for n, f in cases)
pathlib.Path(sys.argv[1]).write_text(f"<testsuites>{body}</testsuites>")
sys.exit(any(f for _, f in cases))
"""
RULES = {
    "checks": {
        "always": {"run": ["/usr/bin/true"], "always": True, "note": "Rest in CI."},
        "suite": {
            "run": [sys.executable, "-B", "{file}", "{report}"],
            "files": ["check_*.py"],
            "seconds": 60,
        },
    }
}
CONDITION = prep.CONDITION


def proof(method, test="g > empty"):
    return {
        "condition": CONDITION,
        "method": method,
        "test": test,
        "input": "an empty name",
    }


@unittest.skipUnless(Path("/usr/bin/sandbox-exec").exists(), "needs macOS")
class Runner(unittest.TestCase):
    def setUp(self):
        self.c = prep.Preparation()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.head = self.c.commit("check_name.py", SUITE)
        self.state = self.c.root / "a state folder"
        self.state.mkdir()

    def run_check(self, *proofs, rules=RULES, name="suite check_name.py", install=None):
        tests = [{"check": "suite", "file": "check_name.py", "proofs": list(proofs)}]
        entry = runner.plan(rules, tests, lambda p: True)[name]
        revision = {"head": self.head, "mergeBase": self.c.parent}
        result = runner.run(self.c.tree, revision, entry, install, "id", self.state)
        self.assertEqual([p.name for p in self.state.glob("run.*")], [])
        return result

    def test_a_fix_fails_before_and_passes_after(self):
        passed, receipt = self.run_check(
            proof("assertion-red"), proof("tip"), proof("neighbor", "g > named")
        )
        self.assertTrue(passed)
        self.assertEqual(
            [(p["method"], p["head"], p["outcome"]) for p in receipt["proof"]],
            [
                ("assertion-red", self.c.parent, "supported"),
                ("tip", self.head, "supported"),
                ("neighbor", self.head, "supported"),
            ],
        )
        self.assertIn("expected old", receipt["proof"][0]["detail"])
        self.assertEqual(receipt["executed"], 2)

    def test_a_test_that_passed_before_proves_no_fix(self):
        passed, receipt = self.run_check(proof("assertion-red", "g > named"))
        self.assertTrue(passed)
        self.assertEqual(receipt["proof"], [])
        self.assertIn("did not fail its assertion", receipt["summary"])

    def test_a_comparison_needs_both_sides(self):
        _, receipt = self.run_check(
            proof("comparison", "g > named"), proof("comparison")
        )
        self.assertEqual([p["test"] for p in receipt["proof"]], ["g > named"])

    def test_a_crash_or_missing_test_is_no_evidence(self):
        self.head = self.c.commit("extra.py", 'case("crash", crash)')
        passed, receipt = self.run_check(
            proof("tip", "g > crash"), proof("tip", "g > absent")
        )
        self.assertFalse(passed)
        self.assertEqual(receipt["proof"], [])
        self.assertIn("crashed", receipt["summary"])
        self.assertIn("missing", receipt["summary"])

    def test_a_failed_assertion_is_a_counterexample(self):
        self.head = self.c.commit("name.py", "def keep(value): return value\n")
        passed, receipt = self.run_check(proof("tip"))
        self.assertFalse(passed)
        self.assertEqual(receipt["proof"][0]["outcome"], "refuted")

    def test_a_repeated_name_is_dropped(self):
        self.head = self.c.commit("extra.py", 'case("empty", empty)')
        _, receipt = self.run_check(proof("tip"))
        self.assertEqual(receipt["proof"], [])

    def test_the_sandbox_holds(self):
        secret = self.c.root / "secret"
        secret.write_text("x")
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        socket.create_connection(("127.0.0.1", port), 3).close()
        ours, theirs = os.openpty()
        self.addCleanup(os.close, ours)
        self.addCleanup(os.close, theirs)
        terminal = os.ttyname(theirs)
        open(terminal).close()
        self.head = self.c.commit(
            "extra.py",
            f"""
case("read", lambda: denied(lambda: open({str(secret)!r}).read()))
case("home", lambda: denied(lambda: os.listdir({str(Path.home())!r})))
case("write", lambda: denied(lambda: open({str(self.c.tree / "made")!r}, "w")))
case("network", lambda: denied(lambda: socket.create_connection(("127.0.0.1", {port}), 3)))
case("terminals", lambda: denied(lambda: open({terminal!r}).close()))
case("environment", lambda: denied(lambda: (_ for _ in ()).throw(OSError()) if "SECRET" not in os.environ else None))
""",
        )
        passed, receipt = self.run_check()
        self.assertTrue(passed, receipt["summary"])
        self.assertEqual(receipt["executed"], 8)
        self.assertFalse((self.c.tree / "made").exists())

    def test_an_install_reaches_nothing_on_this_mac(self):
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        local = self.c.root / "s"
        service = socket.socket(socket.AF_UNIX)
        self.addCleanup(service.close)
        service.bind(str(local))
        service.listen()
        for family, address in (
            (socket.AF_INET, ("127.0.0.1", port)),
            (socket.AF_UNIX, str(local)),
        ):
            with socket.socket(family) as reachable:
                reachable.connect(address)
        room = self.state.resolve()
        cache = room / "cache"
        cache.mkdir()
        self.addCleanup(shutil.rmtree, cache, True)
        for code, works in (
            (
                f"import socket; socket.create_connection(('127.0.0.1', {port}), 3)",
                False,
            ),
            (
                "import socket; s = socket.socket(socket.AF_UNIX); "
                f"s.connect({str(local)!r})",
                False,
            ),
            (f"open({str(cache / 'x')!r}, 'w')", True),
            (f"import os; os.listdir({str(Path.home())!r})", False),
            (f"open({str(self.c.tree / 'made')!r}, 'w')", False),
        ):
            command = [sys.executable, "-B", "-c", code]
            status, output = runner.contained(room, command, room, 30, cache=cache)
            self.assertEqual(status == 0, works, (code, output))

    def test_time_runs_out_and_takes_the_children_along(self):
        rules = json.loads(json.dumps(RULES))
        rules["checks"]["suite"] |= {
            "seconds": 2,
            "run": ["/bin/sh", "-c", "sleep 31.4159 & sleep 31.4159"],
        }
        passed, receipt = self.run_check(rules=rules)
        self.assertFalse(passed)
        self.assertIn("ran out of time", receipt["summary"])
        found = shutil.which("pgrep")
        left = runner.subprocess.run(
            [found, "-f", "sleep 31.4159"], capture_output=True
        )
        self.assertEqual(left.stdout, b"")

    def test_the_check_runs_out_of_the_installs_reach(self):
        self.head = self.c.commit(
            "extra.py",
            """
case("installed", lambda: open("installed").close())
case("moved", lambda: denied(lambda: os.stat(open("installed").read())))
""",
        )
        install = ["/bin/sh", "-c", 'printf %s "$PWD/name.py" > installed']
        passed, receipt = self.run_check(install=install)
        self.assertTrue(passed, receipt["summary"])

    def test_a_failed_install_says_nothing_about_the_change(self):
        for script in ("echo offline; exit 1", "exit 7"):
            passed, receipt = self.run_check(install=["/bin/sh", "-c", script])
            self.assertFalse(passed)
            self.assertTrue(receipt["unfinished"])
            self.assertIn("did not install", receipt["summary"])

    def test_no_report_is_a_failure(self):
        rules = json.loads(json.dumps(RULES))
        rules["checks"]["suite"]["run"] = ["/bin/sh", "-c", "exit 0", "{report}"]
        passed, receipt = self.run_check(rules=rules)
        self.assertFalse(passed)
        self.assertEqual(receipt["executed"], 0)

    def test_an_unknown_revision_fails_its_receipt(self):
        self.head = "0" * 40
        passed, receipt = self.run_check()
        self.assertFalse(passed)
        self.assertIn("The runner failed", receipt["summary"])
        self.assertTrue(receipt["unfinished"])

    def test_only_approved_commands_and_test_files(self):
        def plan(*tests, exists=True):
            return runner.plan(RULES, list(tests), lambda p: exists)

        self.assertEqual(list(plan()), ["always"])
        good = {"check": "suite", "file": "check_name.py"}
        self.assertEqual(list(plan(good)), ["always", "suite check_name.py"])
        for bad in (
            {"check": "other", "file": "check_name.py"},
            {"check": "always", "file": "check_name.py"},
            {"check": "suite"},
            good | {"file": "name.py"},
            good | {"file": "check_/../../x.py"},
            good | {"file": "/check_name.py"},
            good | {"carry": ["name.py"]},
            good | {"proofs": [proof("inspection")]},
            good | {"proofs": [proof("removed-guard")]},
            good | {"proofs": [proof("tip") | {"input": " "}]},
        ):
            with self.assertRaises(ValueError, msg=bad):
                plan(bad)
        with self.assertRaises(ValueError):
            plan(good, good)
        with self.assertRaises(ValueError):
            plan(good, exists=False)


if __name__ == "__main__":
    unittest.main()
