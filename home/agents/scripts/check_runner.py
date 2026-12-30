"""Runs one approved check in a sandboxed throwaway copy and writes its receipt.

The sandbox is macOS's own, through sandbox-exec. A check reads the system, the
toolchain and its copy, writes only its copy and has no network. Installing
dependencies is a separate step that has the network and still sees no home folder.
"""

import json
import os
import shutil
import signal
import subprocess
import time
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import blockquote
from draft_preparation import require

TOOLS = "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
METHODS = {
    "assertion-red",
    "tip",
    "boundary",
    "neighbor",
    "comparison",
    "agreement",
    "recovery",
}
ON_BASE = {"assertion-red", "comparison"}
REPORT_LIMIT = 20_000_000

PROFILE = """(version 1)
(deny default)
(allow process-fork process-exec sysctl-read file-read-metadata)
(allow signal (target same-sandbox))
(allow file-read* (literal "/") (subpath "/System") (subpath "/usr") (subpath "/bin")
  (subpath "/sbin") (subpath "/Library/Developer") (subpath "/Library/Apple")
  (literal "/Library/Preferences/com.apple.dt.Xcode.plist")
  (subpath "/Applications/Xcode.app") (subpath "/opt/homebrew") (subpath "/nix/store") (subpath "/private/var/db/timezone")
  (subpath "/private/var/db/dyld") (subpath (param "ROOM")) (subpath "/dev/fd")
  (literal "/dev/null") (literal "/dev/zero") (literal "/dev/random") (literal "/dev/urandom"))
(allow file-write* (subpath (param "ROOM")) (literal "/dev/null"))
(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo"))
"""
ONLINE = """(allow network-outbound (remote tcp "*:443") (literal "/private/var/run/mDNSResponder"))
(deny network-outbound (remote ip "localhost:*"))
(allow mach-lookup (global-name "com.apple.SystemConfiguration.configd"))
(allow file-read* (subpath "/private/etc") (subpath (param "CACHE")))
(allow file-write* (subpath (param "CACHE")))
"""


def safe_path(path):
    parts = PurePosixPath(path).parts
    return (
        bool(parts)
        and not path.startswith(("/", "-"))
        and ".." not in parts
        and not any(c in path for c in "\0\r\n")
    )


def contained(room, command, tree, limit, *, cache=None):
    """Run in its own process group and end the whole group, whatever the outcome."""
    home = room / "home"
    home.mkdir(exist_ok=True)
    env = {"PATH": TOOLS, "HOME": str(home), "TMPDIR": str(home), "CI": "1"}
    args = ["/usr/bin/sandbox-exec", "-D", f"ROOM={room}"]
    if cache:
        args += ["-D", f"CACHE={cache}"]
        env["BUN_INSTALL_CACHE_DIR"] = str(cache)
    args += ["-p", PROFILE + (ONLINE if cache else ""), *command]
    with (room / "output").open("w+b") as out:
        process = subprocess.Popen(
            args,
            cwd=tree,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            code = process.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            process.wait()
        out.seek(0, os.SEEK_END)
        out.seek(max(0, out.tell() - 4000))
        return code, out.read().decode(errors="replace").strip()


def copy(checkout, revision, tree):
    """An exact checkout of one commit, with no link to the author's folder."""
    tree.mkdir()
    env = {
        "HOME": str(tree.parent),
        "PATH": "/usr/bin:/bin",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
    }

    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "core.hooksPath=/dev/null", *args],
            cwd=tree,
            env=env,
            text=True,
            stderr=subprocess.PIPE,
            timeout=120,
        ).strip()

    git("init", "-q", "--template=")
    source = str(Path(checkout).resolve())
    git("fetch", "-q", "--no-tags", "--no-write-fetch-head", "--", source, revision)
    git("checkout", "-q", "--detach", revision)


def results(report):
    """Each test by its full name. A name used twice proves nothing, so it is dropped."""
    if not report.is_file() or report.is_symlink():
        return None
    if report.stat().st_size > REPORT_LIMIT:
        return None
    data = report.read_bytes()
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        return None
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError:
        return None
    found, repeated = {}, set()
    for case in root.iter("testcase"):
        group = case.get("classname") or ""
        name = (group + " > " if group else "") + (case.get("name") or "")
        failure = case.find("failure")
        if failure is None:
            failure = case.find("error")
        if case.find("skipped") is not None:
            outcome = ("skipped", "")
        elif failure is not None:
            assertion = failure.get("type") == "AssertionError"
            detail = " ".join((failure.get("message") or "failed").split())[:300]
            outcome = ("failed" if assertion else "crashed", detail)
        else:
            outcome = ("passed", "")
        if name in found:
            repeated.add(name)
        found[name] = outcome
    return {k: v for k, v in found.items() if k not in repeated}, len(repeated)


def command_for(rule, file, report):
    words = {"{file}": file or "", "{report}": str(report)}
    command = []
    for part in rule["run"]:
        for word, value in words.items():
            part = part.replace(word, value)
        command.append(part)
    return command


def once(checkout, revision, rule, install, file, carry, head, state):
    """One run on one revision. `carry` brings the tip's test files to the old source."""
    with TemporaryDirectory(dir=state, prefix="run.") as folder:
        room = Path(folder).resolve() / "install"
        room.mkdir()
        tree = room / "tree"
        copy(checkout, revision, tree)
        if revision != head:
            source = room / "tip"
            copy(checkout, head, source)
            for path in carry:
                target = tree / path
                require(
                    (source / path).is_file()
                    and not (source / path).is_symlink()
                    and target.parent.resolve().is_relative_to(tree),
                    "cannot carry " + path,
                )
                target.parent.mkdir(parents=True, exist_ok=True)
                require(not target.is_symlink(), "cannot carry onto a link: " + path)
                shutil.copyfile(source / path, target)
            shutil.rmtree(source)
        if install:
            cache = state / "cache"
            cache.mkdir(exist_ok=True)
            code, output = contained(room, install, tree, 600, cache=cache.resolve())
            require(code == 0, "Dependencies did not install. " + output[-300:])
            # A process the install left behind keeps the network and any file it opened.
            # So the check gets new files. On APFS `cp -c` clones them without the data.
            room = room.with_name("check")
            room.mkdir()
            fresh = room / "tree"
            subprocess.run(["/bin/cp", "-cRp", tree, fresh], check=True, timeout=300)
            tree = fresh
        report = room / "report.xml"
        if rule == blockquote.RULE:
            require(tree.resolve() == tree, "Expected a fresh visual checkout")
            with (tree / "crux-visual.ts").open("xb") as fixture:
                fixture.write((blockquote.HERE / "fixture.ts").read_bytes())
        code, output = contained(
            room, command_for(rule, file, report), tree, rule.get("seconds", 600)
        )
        if rule == blockquote.RULE:
            require(code == 0, "Could not render the Crux item. " + output[-300:])
            return {"code": code, "page": blockquote.page(room)}
        if code is None:
            return {"error": "The check ran out of time."}
        run = {"code": code, "output": output}
        if any("{report}" in part for part in rule["run"]):
            parsed = results(report)
            if parsed is None:
                return {"error": "No readable test report. " + output[-300:]}
            run["tests"], run["repeated"] = parsed
        return run


def observe(proof, tip, base, head, merge_base):
    """What the named test showed, or the reason it shows nothing."""
    test, method = proof["test"], proof["method"]
    now = tip["tests"].get(test, ("missing", ""))
    before = (base or {}).get("tests", {}).get(test, ("missing", ""))
    seen = {k: proof[k] for k in ("condition", "method", "test", "input")}
    if method == "assertion-red":
        if before[0] != "failed":
            why = (base or {}).get("error") or f"it {before[0]} there"
            return None, f"“{test}” did not fail its assertion on the old source: {why}"
        return seen | {
            "head": merge_base,
            "outcome": "supported",
            "detail": f"“{test}” fails on the old source: {before[1]}",
        }, None
    if now[0] == "failed":
        return seen | {
            "head": head,
            "outcome": "refuted",
            "detail": f"“{test}” failed: {now[1]}",
        }, None
    if now[0] != "passed":
        return None, f"“{test}” {now[0]}"
    if method == "comparison" and before[0] != "passed":
        why = (base or {}).get("error") or f"it {before[0]} there"
        return None, f"“{test}” did not pass on the old source: {why}"
    also = " It passes on the old source too." if method == "comparison" else ""
    return seen | {
        "head": head,
        "outcome": "supported",
        "detail": f"“{test}” passes.{also}",
    }, None


def run(checkout, revision, entry, install, key, state):
    """Return (passed, receipt). `unfinished` marks a run that says nothing about the change."""
    head, merge_base = revision["head"], revision["mergeBase"]
    rule, file, proofs = entry["rule"], entry.get("file"), entry.get("proofs", [])
    carry = [file, *entry.get("carry", [])] if file else []
    args = (rule, install, file, carry, head, state)
    started = time.time()
    unfinished = False
    try:
        require(
            all(p["method"] in METHODS for p in proofs), "Unsupported test evidence"
        )
        tip = once(checkout, head, *args)
        if rule == blockquote.RULE:
            tip["version"], tip["renders"] = blockquote.inspect(
                tip["page"], head, state, TOOLS
            )
        base = (
            once(checkout, merge_base, *args)
            if any(p["method"] in ON_BASE for p in proofs) and "error" not in tip
            else None
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        tip, base = {"error": f"The runner failed: {type(exc).__name__}. {exc}"}, None
        unfinished = True
    notes, seen = [], []
    executed = 0
    passed = "error" not in tip and tip["code"] == 0
    if "error" in tip:
        notes.append(tip["error"])
    elif "renders" in tip:
        seen = tip["renders"]
        executed = len(seen)
        failed = [p["input"] for p in seen if p["outcome"] != "supported"]
        passed = not failed
        notes.append(f"Chromium {tip['version']} checked {executed} quotations.")
        if failed:
            notes.append("Failed " + ", ".join(failed) + ".")
    elif "tests" in tip:
        states = [state for state, _ in tip["tests"].values()]
        executed = sum(s in ("passed", "failed", "crashed") for s in states)
        passed = passed and not {"failed", "crashed"} & set(states) and executed > 0
        notes.append(f"{states.count('passed')} of {len(states)} tests passed.")
        if skipped := states.count("skipped"):
            notes.append(f"{skipped} skipped.")
        if tip["repeated"]:
            notes.append(f"{tip['repeated']} repeated names left out.")
        for proof in proofs:
            found, problem = observe(proof, tip, base, head, merge_base)
            seen += [found] if found else []
            notes += [problem + "."] if problem else []
    else:
        executed = 1
        notes.append("The command succeeded." if passed else "The command failed.")
    if not passed and "output" in tip and "tests" not in tip:
        notes.append(tip["output"][-300:])
    if rule.get("note"):
        notes.append(rule["note"])
    return passed, {
        "id": key,
        "isolated": True,
        "executed": executed,
        "status": "passed" if passed else "failed",
        "summary": " ".join(notes),
        "command": command_for(rule, file, "report.xml"),
        "seconds": round(time.time() - started, 1),
        "proof": seen,
        **({"unfinished": True} if unfinished else {}),
    }


def plan(rules, tests, exists):
    """Match the author's tests to approved commands. Always-on checks join by themselves."""
    entries = {
        name: {"rule": rule}
        for name, rule in rules["checks"].items()
        if rule.get("always")
    }
    require(isinstance(tests, list), "tests must be a list")
    for test in tests:
        name, file = test.get("check"), test.get("file")
        rule = rules["checks"].get(name)
        require(
            rule and rule.get("files") and not rule.get("always"),
            f"no approved check called {name}",
        )
        carry = test.get("carry", [])
        for path in [file, *carry]:
            require(
                isinstance(path, str)
                and safe_path(path)
                and any(fnmatchcase(path, glob) for glob in rule["files"])
                and exists(path),
                f"{path} is not a test file this check may run",
            )
        proofs = test.get("proofs", [])
        for proof in proofs:
            require(
                proof.get("method") in METHODS,
                f"the worker cannot produce {proof.get('method')} evidence",
            )
            require(
                all(
                    isinstance(proof.get(k), str) and proof[k].strip()
                    for k in ("condition", "test", "input")
                ),
                "each proof names its condition, test and input",
            )
        key = f"{name} {file}"
        require(key not in entries, f"{file} is listed twice")
        entries[key] = {"rule": rule, "file": file, "carry": carry, "proofs": proofs}
    require(entries, "no checks to run")
    return json.loads(json.dumps(entries))
