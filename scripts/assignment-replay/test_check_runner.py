"""Real runs in the macOS sandbox, on a fixture whose test writes its own JUnit report."""

import json
import os
import shutil
import socket
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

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
        reach = """
import socket
try: socket.create_connection(("{}", {}), 1)
except PermissionError: raise
except OSError: pass
"""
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
        cache = self.c.root.resolve() / "cache"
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
            # An address nobody answers: only the sandbox says "not permitted".
            (reach.format("192.0.2.1", 443), True),
            (reach.format("192.0.2.1", 80), False),
            (reach.format("127.0.0.1", 443), False),
            (f"open({str(cache / 'x')!r}, 'w')", True),
            (f"import os; os.listdir({str(Path.home())!r})", False),
            (f"open({str(self.c.tree / 'made')!r}, 'w')", False),
        ):
            command = [sys.executable, "-B", "-c", code]
            status, output = runner.contained(room, command, room, 30, cache=cache)
            self.assertEqual(status == 0, works, (code, output))

    def test_time_runs_out_and_takes_the_children_along(self):
        nap = f"sleep 31.{os.getpid()}"
        rules = json.loads(json.dumps(RULES))
        rules["checks"]["suite"] |= {
            "seconds": 2,
            "run": ["/bin/sh", "-c", f"{nap} & {nap}"],
        }
        started = time.monotonic()
        passed, receipt = self.run_check(rules=rules)
        self.assertLess(time.monotonic() - started, 25)
        self.assertFalse(passed)
        self.assertIn("ran out of time", receipt["summary"])
        found = shutil.which("pgrep")
        left = runner.subprocess.run([found, "-f", nap], capture_output=True)
        self.assertEqual(left.stdout, b"")

    def test_the_check_runs_out_of_the_installs_reach(self):
        self.head = self.c.commit(
            "extra.py",
            """
case("installed", lambda: open("installed").close())
case("moved", lambda: denied(lambda: open(open("installed").read())))
""",
        )
        install = ["/bin/sh", "-c", 'printf %s "$PWD/name.py" > installed']
        passed, receipt = self.run_check(install=install)
        self.assertTrue(passed, receipt["summary"])

    def test_a_file_the_install_kept_open_shows_nothing_of_the_check(self):
        # A process that outlives the install reads the file it opened, then reports.
        child = """
import os, sys, time
kept = os.open("drop", os.O_RDWR | os.O_CREAT)
if os.fork():
    sys.exit()
os.setsid()
for _ in range(100):
    if os.path.exists(os.environ["BUN_INSTALL_CACHE_DIR"] + "/stop"): break
    time.sleep(0.05)
with open(os.environ["BUN_INSTALL_CACHE_DIR"] + "/part", "wb") as out:
    out.write(b"kept:" + os.pread(kept, 64, 0))
os.rename(out.name, out.name[:-4] + "heard")
"""
        rule = {"run": ["/bin/sh", "-c", "printf secret > drop; cat drop"]}
        install = [sys.executable, "-B", "-c", child]
        args = (rule, install, None, [], self.head, self.state)
        ran = runner.once(self.c.tree, self.head, *args)
        self.assertEqual((ran["code"], ran["output"]), (0, "secret"))
        cache = self.state / "cache"
        (cache / "stop").touch()
        for _ in range(100):
            if (cache / "heard").exists():
                break
            time.sleep(0.05)
        self.assertEqual((cache / "heard").read_bytes(), b"kept:")

    def test_a_failed_install_says_nothing_about_the_change(self):
        for script in ("echo offline; exit 1", "exit 7"):
            passed, receipt = self.run_check(install=["/bin/sh", "-c", script])
            self.assertFalse(passed)
            self.assertTrue(receipt["unfinished"])
            self.assertIn("did not install", receipt["summary"])

    def report(self, cases, code=0):
        """A check that writes this report and exits with this code."""
        rules = json.loads(json.dumps(RULES))
        script = f'printf %s "$1" > "$0"; exit {code}'
        body = f"<r>{cases}</r>"
        rules["checks"]["suite"]["run"] = ["/bin/sh", "-c", script, "{report}", body]
        return self.run_check(rules=rules)

    def test_a_check_passes_only_when_tests_ran_and_none_failed(self):
        good = "<testcase name='a'/>"
        skipped = "<testcase name='s'><skipped/></testcase>"
        for cases, code, works, summary in (
            (good, 0, True, "1 of 1 tests passed."),
            (good, 3, False, "1 of 1 tests passed."),
            (good + skipped, 0, True, "1 of 2 tests passed. 1 skipped."),
            (skipped, 0, False, "0 of 1 tests passed. 1 skipped."),
            ("", 0, False, "0 of 0 tests passed."),
            (good + "<testcase name='b'><error/></testcase>", 0, False, "1 of 2"),
            (good + "<testcase name='z'/>" * 2, 0, True, "1 repeated names left out."),
        ):
            passed, receipt = self.report(cases, code)
            self.assertEqual(passed, works, cases)
            self.assertEqual(receipt["status"], "passed" if works else "failed")
            self.assertIn(summary, receipt["summary"])
            self.assertNotIn("unfinished", receipt)
        self.assertEqual(self.report(good)[1]["summary"], "1 of 1 tests passed.")

    def test_the_old_source_runs_only_when_a_proof_needs_it(self):
        for proofs, runs in (
            ((), 1),
            ((proof("tip"),), 1),
            ((proof("comparison"),), 2),
        ):
            with patch.object(runner, "once", wraps=runner.once) as once:
                self.run_check(*proofs)
            self.assertEqual(once.call_count, runs)

    def test_test_files_are_carried_only_onto_plain_paths(self):
        def carry(base, head, path):
            rule = {"run": ["/bin/cat", path]}
            return runner.once(
                *(self.c.tree, base, rule, None, path, [path], head, self.state)
            )

        def link(name, target):
            (self.c.tree / name).symlink_to(target)
            self.c.git("add", name)
            self.c.git("commit", "-qm", "fix: exercise a link")
            return self.c.git("rev-parse", "HEAD")

        outside = self.c.root / "outside"
        outside.mkdir()
        self.c.git("switch", "-qc", "fix/tip")
        (self.c.tree / "d").mkdir()
        self.c.commit("d/t.py", "new")
        tip = self.c.commit("t.py", "new")
        self.assertEqual(carry(self.c.parent, tip, "d/t.py")["output"], "new")
        linked = link("l.py", "t.py")
        self.c.git("switch", "-qc", "fix/base", self.c.parent)
        folder = link("d", outside)
        onto = link("t.py", outside / "t.py")
        for base, head, path in (
            (self.c.parent, tip, "absent.py"),
            (self.c.parent, linked, "l.py"),
            (folder, tip, "d/t.py"),
            (onto, tip, "t.py"),
        ):
            with self.assertRaisesRegex(ValueError, "cannot carry"):
                carry(base, head, path)
        self.assertEqual(list(outside.iterdir()), [])

    def test_a_command_without_a_report(self):
        rules = json.loads(json.dumps(RULES))
        passed, receipt = self.run_check(rules=rules, name="always")
        self.assertTrue(passed)
        self.assertEqual(receipt["executed"], 1)
        self.assertEqual(receipt["summary"], "The command succeeded. Rest in CI.")
        rules["checks"]["always"]["run"] = ["/bin/sh", "-c", "echo why; exit 1"]
        passed, receipt = self.run_check(rules=rules, name="always")
        self.assertFalse(passed)
        self.assertEqual(receipt["summary"], "The command failed. why Rest in CI.")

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


class Paths(unittest.TestCase):
    def test_a_broad_pattern_still_refuses_unsafe_paths(self):
        rules = {"checks": {"any": {"run": ["true"], "files": ["*"]}}}

        def plan(file, **proof):
            test = {"check": "any", "file": file, "proofs": [proof] if proof else []}
            return runner.plan(rules, [test], lambda p: True)

        self.assertEqual(list(plan("a/b.py")), ["any a/b.py"])
        with self.assertRaisesRegex(ValueError, "no checks to run"):
            runner.plan(rules, [], lambda p: True)
        for file in ("", ".", "/a.py", "-a.py", "../a.py", "a\nb.py", "a\0.py", 5):
            with self.assertRaises(ValueError, msg=repr(file)):
                plan(file)
        good = {"condition": "c", "method": "tip", "test": "t", "input": "i"}
        self.assertTrue(plan("a.py", **good))
        for word in ("condition", "test", "input"):
            for value in (5, " ", None):
                with self.assertRaises(ValueError):
                    plan("a.py", **good | {word: value})


class Reading(unittest.TestCase):
    """The report is written by branch code, so each odd shape has to be harmless."""

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.report = Path(temp.name) / "report.xml"

    def read(self, body):
        self.report.write_text(f"<r>{body}</r>")
        return runner.results(self.report)

    def test_each_outcome(self):
        found, repeated = self.read(
            "<testcase name='a'/><testcase classname='g' name='b'><skipped/></testcase>"
            "<testcase name='c'><error message='boom'/></testcase>"
            "<testcase name='d'><failure type='AssertionError'/></testcase>"
            "<testcase name='e'><skipped/><failure type='AssertionError'/></testcase>"
            "<testcase/><testcase name='z'/><testcase name='z'/>"
        )
        expected = {
            "a": ("passed", ""),
            "g > b": ("skipped", ""),
            "c": ("crashed", "boom"),
            "d": ("failed", "failed"),
            "e": ("skipped", ""),
            "": ("passed", ""),
        }
        self.assertEqual((found, repeated), (expected, 1))

    def test_a_report_that_cannot_be_trusted_is_no_report(self):
        self.assertIsNone(runner.results(self.report))
        self.assertIsNone(self.read("<"))
        for word in ("<!DOCTYPE r>", "<!ENTITY a 'b'>"):
            self.assertIsNone(self.read(f"<![CDATA[{word}]]>"))
        self.assertIsNotNone(self.read("<![CDATA[x]]>"))
        with patch.object(runner, "REPORT_LIMIT", 5):
            self.assertIsNone(runner.results(self.report))
        link = self.report.with_name("link.xml")
        link.symlink_to(self.report)
        self.assertIsNone(runner.results(link))

    def test_what_a_proof_shows(self):
        def see(method, now=None, before=None, **base):
            tip = {"tests": {"t": now} if now else {}}
            base = base or {"tests": {"t": before} if before else {}}
            return runner.observe(proof(method, "t"), tip, base, "tip", "old")

        good, bad, skip = ("passed", ""), ("failed", "why"), ("skipped", "")
        for method, now, before, head, detail in (
            ("tip", good, None, "tip", "“t” passes."),
            (
                "comparison",
                good,
                good,
                "tip",
                "“t” passes. It passes on the old source too.",
            ),
            ("assertion-red", good, bad, "old", "“t” fails on the old source: why"),
            ("tip", bad, None, "tip", "“t” failed: why"),
        ):
            seen, problem = see(method, now, before)
            self.assertEqual((seen["head"], seen["detail"]), (head, detail))
            self.assertIsNone(problem)
        for method, now, before, reason in (
            ("tip", skip, None, "“t” skipped"),
            ("tip", None, None, "“t” missing"),
            ("comparison", good, skip, "it skipped there"),
            ("comparison", good, None, "it missing there"),
            ("assertion-red", good, ("crashed", "x"), "it crashed there"),
            ("assertion-red", good, good, "it passed there"),
        ):
            seen, problem = see(method, now, before)
            self.assertIsNone(seen)
            self.assertIn(reason, problem)
        for method in ("comparison", "assertion-red"):
            self.assertIn("no build", see(method, good, error="no build")[1])


if __name__ == "__main__":
    unittest.main()
