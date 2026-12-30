"""Only worker-owned checks can supply visual conditions and render evidence."""

import hashlib
import json
import subprocess
from functools import lru_cache
from pathlib import Path

import blockquote
from draft_preparation import require

CHECKS = {blockquote.ID: blockquote}
NAMES = {check.NAME for check in CHECKS.values()}
POLICY = Path(__file__).resolve().parents[1] / "delivery/repositories.json"


def required_work():
    """An older merged policy cannot silently drop a known assignment's requirement."""
    return {
        work: key
        for repo in json.loads(POLICY.read_text())["repositories"].values()
        for key, trigger in repo.get("visualTriggers", {}).items()
        for work in trigger["work"]
    }


REQUIRED = required_work()


def sources(check):
    paths = (
        Path(__file__),
        Path(__file__).with_name("check_runner.py"),
        Path(check.__file__),
    )
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}


LOADED = {check: sources(check) for check in CHECKS.values()}


def for_rule(rule):
    if "visual" not in rule:
        return None
    check = CHECKS.get(rule["visual"])
    require(check and check.RULE == rule, "Unsupported visual check")
    return check


def entry(check):
    """Bind the plan to the checker contents, independent of its install path."""
    files = sources(check)
    require(
        files == LOADED[check],
        "Visual checker code changed during this pass. Reassign on the next pass",
    )
    for name in check.ASSETS:
        files[name] = hashlib.sha256((check.HERE / name).read_bytes()).hexdigest()
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return {"rule": check.RULE, "checker": digest}


@lru_cache(maxsize=32)
def changed(checkout, base, head):
    """Both sides of a rename matter. Only the two pinned commits define the diff."""
    paths = subprocess.check_output(
        [
            "git",
            "diff",
            "--no-ext-diff",
            "--no-renames",
            "--name-only",
            "-z",
            f"{base}...{head}",
        ],
        cwd=checkout,
        timeout=10,
    )
    return frozenset(paths.decode().split("\0")) - {""}


def plan(work, rules, checkout, base, head):
    """Select each approved check once, even when both the ticket and paths match."""
    triggers = rules.get("visualTriggers", {})
    if work in REQUIRED:
        require(
            work in triggers.get(REQUIRED[work], {}).get("work", []),
            f"No approved {work} visual check for this repository",
        )
    conditions, checks = [], {}
    for key, trigger in triggers.items():
        assigned = work in trigger["work"]
        if not assigned and changed(checkout, base, head).isdisjoint(trigger["paths"]):
            continue
        check = CHECKS.get(key)
        require(
            check and rules.get("checks", {}).get(check.NAME) == check.RULE,
            f"No approved {work if assigned else key} visual check for this repository",
        )
        conditions.extend(check.CONDITIONS)
        checks[check.NAME] = entry(check)
    return {"checks": checks, "conditions": conditions, "install": rules.get("install")}


def validate(required, spec):
    """Compare saved results against today's policy, including newly required checks."""
    visual = [c for c in spec["conditions"] if c["kind"] == "visual"]
    checks = {}
    for name, saved in spec["checks"].items():
        require(
            all(p["method"] != "render" for p in saved.get("proofs", [])),
            "Only the worker's browser can supply render evidence",
        )
        if "visual" in saved.get("rule", {}) or name in NAMES:
            checks[name] = saved
    require(
        visual == required["conditions"]
        and checks == required["checks"]
        and (not checks or spec["install"] == required["install"]),
        "Reassign this work. The required visual checks or their conditions changed",
    )
