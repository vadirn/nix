"""Delivery observations for CRUX-36. The optional browser trial uses a disposable checkout."""

import hashlib
import json
import os
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "home/agents/scripts"))
import blockquote
import check_runner as runner
import delivery_worker as worker
import draft_preparation as prep
import test_preparation
import test_worker
from delivery_guard import Host

POLICY = json.loads((blockquote.HERE.parent / "repositories.json").read_text())
CRUX = POLICY["repositories"]["vadirn/crux"]
CELLS = {"body/light", "log/light", "body/dark", "log/dark"}


class Assign(unittest.TestCase):
    def setUp(self):
        self.w = w = test_worker.Work()
        w.setUp()
        self.addCleanup(w.doCleanups)
        w.rules = deepcopy(test_worker.RULES)
        self.checks = w.rules["repositories"]["demo/app"]["checks"]
        self.checks["blockquotes"] = CRUX["checks"]["blockquotes"]
        w.problem = "paused"

    def test_only_the_work_item_adds_four_distinct_visual_claims(self):
        w = self.w
        response = w.ask(work="CRUX-36", conditions=[], tests=[])
        self.assertTrue(response["accepted"], response["answer"])
        spec = json.loads(w.job()["spec"])
        self.assertEqual(set(spec["checks"]), {"types", "blockquotes"})
        self.assertEqual({c["kind"] for c in spec["conditions"]}, {"visual"})
        self.assertEqual(len({c["text"] for c in spec["conditions"]}), 4)
        self.assertEqual(
            json.loads(w.claims()[0]["authority"])["plan"]["methods"], [["visual"]] * 4
        )
        del self.checks["blockquotes"]
        w.problem = None
        w.go()
        self.assertIn("No approved CRUX-36", w.job()["attention"])
        self.assertFalse(w.checked)
        self.assertEqual(w.github.pushed, 0)

    def test_no_browser_for_normal_work(self):
        self.w.problem = None
        self.assertTrue(self.w.ask()["accepted"])
        self.assertNotIn("blockquotes", json.loads(self.w.job()["spec"])["checks"])
        self.assertEqual(self.w.github.created, 1)

    def test_an_old_policy_cannot_silently_skip_visual_verification(self):
        del self.checks["blockquotes"]
        self.assertIn("No approved CRUX-36", self.w.ask(work="CRUX-36")["answer"])
        self.assertFalse(self.w.claims())

    def test_the_author_cannot_choose_a_render_method_or_a_browser_command(self):
        w = self.w
        test = w.request()["tests"][0]
        test["proofs"][0]["method"] = "render"
        self.assertIn("cannot produce render", w.ask(tests=[test])["answer"])
        self.assertIn(
            "no approved check",
            w.ask(tests=[dict(test, check="blockquotes")])["answer"],
        )
        self.assertIn(
            "cannot prove",
            w.ask(conditions=[{"kind": "visual", "text": "Looks good"}])["answer"],
        )
        self.assertFalse(w.claims())

    def test_legacy_render_plans_stop_even_on_resume(self):
        legacy = {
            "checks": {"old": {"proofs": [{"method": "render"}]}},
            "conditions": [],
        }
        with self.assertRaisesRegex(ValueError, "browser"):
            blockquote.validate(None, CRUX, legacy)
        with self.assertRaisesRegex(ValueError, "Reassign"):
            blockquote.validate(
                "CRUX-36",
                CRUX,
                {"checks": {}, "conditions": [], "install": CRUX["install"]},
            )


class Measurements(unittest.TestCase):
    def setUp(self):
        self.images = {"light": "first", "dark": "second"}
        self.rows = {
            key: {
                "indent": 8,
                "contrast": 3,
                "aligned": True,
                "fits": True,
                "visible": True,
            }
            for key in CELLS
        }

    def observe(self):
        return blockquote.observations(self.rows, "head", self.images)

    def test_each_measurement_is_required_and_bound_to_the_tip(self):
        proof = self.observe()
        self.assertEqual({p["input"] for p in proof}, CELLS)
        self.assertEqual({p["head"] for p in proof}, {"head"})
        self.assertEqual({p["outcome"] for p in proof}, {"supported"})
        for change in [
            {"indent": 7.99},
            {"contrast": 2.9999},
            {"visible": False},
            {"fits": False},
            {"aligned": False},
        ]:
            with self.subTest(change=change), patch.dict(self.rows["log/dark"], change):
                self.assertEqual(
                    [p["input"] for p in self.observe() if p["outcome"] == "refuted"],
                    ["log/dark"],
                )

    def test_missing_or_malformed_is_not_a_visual_verdict(self):
        for change in [
            {"indent": True},
            {"contrast": float("nan")},
            {"visible": None},
        ]:
            with (
                patch.dict(self.rows["log/dark"], change),
                self.assertRaises(ValueError),
            ):
                self.observe()
        del self.rows["log/dark"]
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.observe()

    def test_browser_failure_leaves_a_retryable_check_without_proof(self):
        with (
            patch.object(runner, "once", return_value={"code": 0, "page": b"static"}),
            patch.object(
                blockquote,
                "inspect",
                side_effect=subprocess.TimeoutExpired("browser", 60),
            ),
        ):
            passed, receipt = runner.run(
                None,
                {"head": "tip", "mergeBase": "base"},
                {"rule": blockquote.RULE},
                None,
                "key",
                None,
            )
        self.assertFalse(passed)
        self.assertTrue(receipt["unfinished"])
        self.assertEqual(receipt["proof"], [])
        self.assertEqual(receipt["executed"], 0)

    def test_only_bounded_static_page_data_crosses_the_boundary(self):
        with TemporaryDirectory() as root:
            room = Path(root)
            page = room / "page.json"
            for content in [
                b"[]",
                b" " * 2_000_001,
                b'{"head":"style","body":"body","css":"style","pass":true}',
            ]:
                page.write_bytes(content)
                with self.assertRaises(ValueError):
                    blockquote.page(room)
            page.unlink()
            page.symlink_to(blockquote.HERE / "fixture.ts")
            with self.assertRaises(OSError):
                blockquote.page(room)


@unittest.skipUnless(
    os.getenv("CRUX_VISUAL_TRIAL"),
    "needs Crux, Chromium and the installed SDLC package",
)
class Trial(unittest.TestCase):
    base = "a95a483db5c855fd8eb14a8a63eb2ebfca2bc533"
    mark = ".markdown blockquote { border-inline-start: 3px solid var(--muted); padding-inline-start: calc(3 * var(--rhythm)); }"
    filled = (
        mark
        + ".markdown blockquote {background: var(--ink); color: var(--ground); border-color: #777;}"
    )

    def prepare(self, request):
        store = Path.home() / "Library/Application Support/Solo/packages/sdlc"
        self.assertEqual((store / "current").read_text().strip(), POLICY["sdlc"])
        program = store / POLICY["sdlc"] / "package/bin/prepare"
        packet = {
            "artifacts": [{"id": 1, "kind": "input", "body": json.dumps(request)}]
        }
        output = subprocess.check_output(
            ["bun", program], input=json.dumps(packet), text=True, timeout=15
        )
        return json.loads(json.loads(output)["writes"][0]["body"])

    def trial(self, root, variant, css, expected):
        c = test_preparation.Preparation()
        c.tree = root / variant
        runner.copy(os.environ["CRUX_VISUAL_TRIAL"], self.base, c.tree)
        c.git("switch", "-qc", "fix/quote")
        c.git("remote", "add", "origin", "https://github.com/vadirn/crux.git")
        c.git("update-ref", "refs/remotes/origin/main", self.base)
        path = "src/app.css"
        head = c.commit(path, (c.tree / path).read_text() + "\n" + css + "\n")
        github = Mock()
        github.return_value.base.return_value = self.base
        host = Host(root / (variant + ".sqlite"))
        w = worker.Worker(host, POLICY, state=root, inbox=root, github=github)
        draft = {
            "title": "fix: distinguish quotations",
            "description": "Inspect a synthetic quote.",
            "parts": [
                {
                    "title": "Quotes",
                    "text": "Show the quoted text.",
                    "files": [path],
                    "check": "Is the line visible?",
                }
            ],
        }
        w.assign(
            {
                "checkout": str(c.tree),
                "base_branch": "main",
                "work": "CRUX-36",
                "conditions": [],
                "tests": [],
                "draft": draft,
            },
            "trial",
            "author",
        )
        job = w.rows("SELECT * FROM delivery_job")[0]
        ref = job["ref"]
        _, grant, current = w.claim(ref)
        spec = json.loads(job["spec"])
        blockquote.validate(grant["work"], CRUX, spec)
        w.settle_checks(job, spec, "author", current, "main")
        w.check = Mock(side_effect=AssertionError("settled check repeated"))
        w.settle_checks(job, spec, "author", current, "main")
        request, _, _ = prep.preparation_request(host, ref, "author", current, draft)
        checks = {c["name"]: c for c in request["checks"]}
        self.assertEqual(checks["types"]["state"], "passed", checks["types"])
        receipt = checks["blockquotes"]["receipt"]
        proof = receipt["proof"]
        self.assertEqual(receipt["executed"], 4)
        self.assertEqual({p["input"] for p in proof}, CELLS)
        self.assertEqual({p["head"] for p in proof}, {head})
        self.assertEqual(
            {p["input"] for p in proof if p["outcome"] == "refuted"}, expected
        )
        self.assertEqual(receipt["status"], "failed" if expected else "passed")
        for p in proof:
            image = root / "renders" / p["detail"].split()[-1]
            self.assertEqual(hashlib.sha256(image.read_bytes()).hexdigest(), image.stem)
        packet = self.prepare(request)
        self.assertEqual(
            packet["status"], "blocked" if expected else "prepared", packet.get("gaps")
        )
        if not expected:
            for cell in list(proof):
                proof.remove(cell)
                gap = self.prepare(request)
                self.assertEqual(gap["status"], "blocked")
                self.assertEqual(
                    [
                        e["condition"]
                        for e in gap["evidence"]
                        if e["verdict"] == "Unverified"
                    ],
                    [cell["condition"]],
                )
                proof.append(cell)
            proof[0]["head"] = self.base
            self.assertEqual(self.prepare(request)["status"], "blocked")
        github.return_value.push.assert_not_called()
        github.return_value.publish.assert_not_called()
        return {p["input"]: p for p in proof}

    def test_dark_log_with_invisible_text_blocks_the_draft(self):
        css = (
            self.filled
            + "@media (prefers-color-scheme: dark) {article.entry .markdown blockquote {color: var(--ink);}}"
        )
        with TemporaryDirectory() as root:
            proof = self.trial(Path(root), "invisible-log", css, {"log/dark"})
            self.assertIn("failed visible ·", proof["log/dark"]["detail"])

    def test_a_solid_fill_cannot_stand_in_for_the_line(self):
        css = self.filled + ".markdown blockquote {border-color: transparent;}"
        with TemporaryDirectory() as root:
            proof = self.trial(Path(root), "no-line", css, CELLS)
            for row in proof.values():
                self.assertIn("failed contrast ·", row["detail"])

    def test_readable_quotes_with_a_line_on_a_colored_fill_pass(self):
        with TemporaryDirectory() as root:
            self.trial(Path(root), "readable", self.filled, set())

    def test_worker_to_installed_preparation(self):
        with TemporaryDirectory() as root:
            for variant, css, failures in [
                ("unchanged", "", CELLS),
                ("visible", self.mark, set()),
                (
                    "body-only",
                    self.mark.replace(".markdown", ".body.markdown"),
                    {"log/light", "log/dark"},
                ),
                (
                    "dark-invisible",
                    self.mark
                    + " @media (prefers-color-scheme:dark){.markdown blockquote{border-color:transparent}}",
                    {"body/dark", "log/dark"},
                ),
            ]:
                with self.subTest(case=variant):
                    self.trial(Path(root), variant, css, failures)

    def test_browser_refuses_active_markup_before_taking_a_screenshot(self):
        with TemporaryDirectory() as root:
            data = json.dumps(
                {
                    "head": "<title>Test</title>",
                    "css": "p {}",
                    "body": "<script></script>",
                }
            ).encode()
            with self.assertRaisesRegex(ValueError, "Unexpected markup"):
                blockquote.inspect(data, "head", Path(root), runner.TOOLS)
            self.assertEqual(list(Path(root).iterdir()), [])
