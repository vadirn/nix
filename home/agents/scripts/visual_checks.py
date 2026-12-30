"""Only worker-owned checks can supply visual conditions and render evidence."""

import hashlib
import json
from pathlib import Path

import blockquote
from draft_preparation import require

CHECKS = {blockquote.WORK: blockquote}
NAMES = {check.NAME for check in CHECKS.values()}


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


def add(work, conditions, checks):
    if check := CHECKS.get(work):
        conditions.extend(check.CONDITIONS)
        checks[check.NAME] = entry(check)


def validate(work, rules, spec):
    """Reconstruct the required check even when the saved plan predates it."""
    selected = CHECKS.get(work)
    visual = [c for c in spec["conditions"] if c["kind"] == "visual"]
    checks = {}
    for name, saved in spec["checks"].items():
        require(
            all(p["method"] != "render" for p in saved.get("proofs", [])),
            "Only the worker's browser can supply render evidence",
        )
        if "visual" in saved.get("rule", {}) or name in NAMES:
            checks[name] = saved
    if not selected:
        require(not visual and not checks, "Unsupported visual assignment")
        return
    require(
        rules.get("checks", {}).get(selected.NAME) == selected.RULE
        and rules.get("install") == spec["install"],
        f"No approved {work} visual check for this repository",
    )
    require(
        visual == selected.CONDITIONS and checks == {selected.NAME: entry(selected)},
        f"Reassign {work}. The visual checker or its conditions changed",
    )
