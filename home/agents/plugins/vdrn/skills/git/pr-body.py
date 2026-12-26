"""Compose one proposed PR body. Only the visible gh command in /git pr can send it."""

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

FIELDS = "url,state,title,headRefOid,body"
GUIDE = re.compile(
    r"^<!-- guide: [0-9a-f]{7,64} -->\r?\n## Guide\r?\n.*?^<!-- /guide -->(?=\r?$)",
    re.MULTILINE | re.DOTALL,
)
VERIFICATION = re.compile(
    r"^## Verification\r?\n(?:\r?\n|> Stale:[^\n]*\n)*"
    r"<!-- verify: tip [0-9a-f]{7,64} -->(?=\r?$)",
    re.MULTILINE,
)
END = "<!-- /verify -->"
MARK = re.compile(r"<!-- /?(?:guide|verify)\b")
# A comment at the start of a line, or a fence that may open inside a list or a quote.
OPENING = re.compile(
    r"^(?: {0,3}(<!--)|(?:[ \t>]|[-*+][ \t]|\d{1,9}[.)][ \t])*(`{3,}(?=[^`\r\n]*\r?$)|~{3,}))",
    re.MULTILINE,
)
OWN = re.compile(r"<!-- (?:guide: [0-9a-f]+|verify: tip [0-9a-f]+|/guide|/verify) -->")
NO_GRAPHQL = "GitHub GraphQL is not available"
LIMIT = 65536


def read(path):
    return Path(path).read_bytes().decode("utf-8")


def fences(body):
    """Spans of fenced code. An unclosed fence runs to the end, as GitHub renders it."""
    spans = []
    at = 0
    while opening := OPENING.search(body, at):
        if opening[1]:
            end = body.find("-->", opening.end())
            at = end if end >= 0 else opening.end()
            continue
        mark = opening[2]
        closing = re.compile(
            rf"^[ \t>]*{mark[0]}{{{len(mark)},}}[ \t]*\r?$", re.MULTILINE
        ).search(body, opening.end())
        at = closing.end() if closing else len(body)
        spans.append((opening.start(), at))
    return spans


def canonical(pr):
    """Give a REST answer the field names and state that gh pr view uses."""
    if "html_url" not in pr:
        return pr
    return {
        "url": pr["html_url"],
        "state": pr["state"].upper(),
        "title": pr["title"],
        "headRefOid": pr["head"]["sha"],
        "body": pr["body"] or "",
    }


def fetch(url):
    view = subprocess.run(
        ["gh", "pr", "view", url, "--json", FIELDS],
        check=False,
        capture_output=True,
        text=True,
    )
    if not view.returncode:
        return json.loads(view.stdout)
    target = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/pull/(\d+)", url)
    if NO_GRAPHQL not in view.stderr or not target:
        raise ValueError(view.stderr.strip() or "Could not read the PR.")
    path = f"repos/{target[1]}/pulls/{target[2]}"
    return canonical(json.loads(subprocess.check_output(["gh", "api", path])))


def snapshot(path):
    pr = canonical(json.loads(read(path)))
    if pr["state"] != "OPEN" or not all(
        isinstance(pr[k], str) for k in FIELDS.split(",")
    ):
        raise ValueError("Expected a snapshot of an open pull request.")
    return pr


def check(path, url):
    before = snapshot(path)
    if url != before["url"] or not url.startswith("https://"):
        raise ValueError("The PR URL differs from the snapshot.")
    if fetch(url) != before:
        raise ValueError(
            "The PR changed. Keep the proposal and reconcile a new snapshot."
        )


def sections(body):
    fenced = fences(body)

    def inside(match):
        return any(start <= match.start() < stop for start, stop in fenced)

    def headings(name):
        found = re.finditer(rf"^## {name}[ \t]*\r?$", body, re.MULTILINE)
        return sum(not inside(heading) for heading in found)

    if any(inside(mark) for mark in MARK.finditer(body)):
        raise ValueError("A section mark sits inside a code fence.")
    guide = GUIDE.search(body)
    verification = VERIFICATION.search(body)
    if any(
        body.count(mark) != int(bool(guide)) for mark in ("<!-- guide:", "<!-- /guide")
    ):
        raise ValueError("Ambiguous guide marks.")
    if guide and headings("Guide") != 1:
        raise ValueError("Ambiguous Guide heading.")
    if body.count("<!-- verify:") != int(bool(verification)):
        raise ValueError("Ambiguous verification marks.")
    if verification and headings("Verification") != 1:
        raise ValueError("Ambiguous Verification heading.")
    result = {"guide": guide.span() if guide else None, "verification": None}
    end = -1
    if verification:
        stops = re.compile(r"^(?:#{1,2} |<!-- guide:)", re.MULTILINE).finditer(
            body, verification.end()
        )
        limit = next((s.start() for s in stops if not inside(s)), len(body))
        end = body.find(END, verification.end(), limit)
        if end >= 0:
            limit = end + len(END)
        result["verification"] = (verification.start(), limit)
        if guide and guide.start() < limit and guide.end() > verification.start():
            raise ValueError("Guide and verification overlap.")
    if body.count(END) != int(end >= 0):
        raise ValueError("Ambiguous verification end mark.")
    return result


def replace_text(body, old, new):
    start = body.find(old)
    if not old or start < 0 or body.find(old, start + 1) >= 0:
        raise ValueError("Quote one unique passage from the current description.")
    spans = sections(body)
    for span in spans.values():
        if span and start < span[1] and start + len(old) > span[0]:
            raise ValueError("A description edit crosses a protected section.")
    edited = body[:start] + new + body[start + len(old) :]
    after = sections(edited)
    for key, span in spans.items():
        if bool(span) != bool(after[key]) or (
            span and body[slice(*span)] != edited[slice(*after[key])]
        ):
            raise ValueError("A description edit changed a protected section.")
    return edited


def put(body, kind, text, previous=None):
    nl = "\r\n" if "\r\n" in body and "\n" not in body.replace("\r\n", "") else "\n"
    text = text.replace("\r\n", "\n").rstrip("\n").replace("\n", nl)
    if kind == "verification" and not text.endswith(END):
        text += nl + END
    if sections(text)[kind] != (0, len(text)) or (
        kind == "guide" and "<!-- part:" not in text
    ):
        raise ValueError(f"Expected one complete {kind} block.")
    span = sections(body)[kind]
    if span:
        start, stop = span
        if kind == "verification" and not body[start:stop].endswith(END):
            if not previous:
                raise ValueError(
                    "Legacy verification has no end mark. Supply its exact previous text."
                )
            old = previous.replace("\r\n", "\n").rstrip("\n").replace("\n", nl)
            if (
                not old
                or not body[start:stop].startswith(old)
                or sections(old)[kind] is None
            ):
                raise ValueError("Previous verification differs from the PR.")
            stop = start + len(old)
            if stop < len(body) and body[stop] not in "\r\n":
                raise ValueError("Previous verification ends mid-line.")
        kept = Counter(text.splitlines())
        lost = []
        for line in body[start:stop].splitlines():
            if kept[line]:
                kept[line] -= 1
            elif line.strip() and not OWN.fullmatch(line):
                lost.append(line)
        if lost:
            print(f"Removed from {kind}:", *lost, sep="\n", file=sys.stderr)
        edited = body[:start] + text + body[stop:]
    else:
        if previous is not None:
            raise ValueError("Expected an existing verification section.")
        gap = (
            ""
            if not body or body.endswith(nl * 2)
            else nl
            if body.endswith(nl)
            else nl * 2
        )
        edited = body + gap + text + nl
    sections(edited)
    return edited


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    guard = commands.add_parser("check")
    guard.add_argument("snapshot")
    guard.add_argument("url")
    build = commands.add_parser("compose")
    base = build.add_mutually_exclusive_group(required=True)
    base.add_argument("--snapshot")
    base.add_argument("--description")
    build.add_argument(
        "--replace", nargs=2, action="append", default=[], metavar=("OLD", "NEW")
    )
    build.add_argument("--guide")
    build.add_argument("--verification")
    build.add_argument("--previous-verification")
    build.add_argument("--out", required=True)
    args = parser.parse_args()
    if args.action == "check":
        check(args.snapshot, args.url)
        return
    if args.previous_verification and not args.verification:
        parser.error("--previous-verification needs --verification")
    body = snapshot(args.snapshot)["body"] if args.snapshot else read(args.description)
    sections(body)
    for old, new in args.replace:
        body = replace_text(body, read(old), read(new))
    if args.guide:
        body = put(body, "guide", read(args.guide))
    if args.verification:
        previous = (
            read(args.previous_verification) if args.previous_verification else None
        )
        body = put(body, "verification", read(args.verification), previous)
    if len(body) > LIMIT:
        raise ValueError(f"The proposed body exceeds {LIMIT} characters.")
    with open(args.out, "xb") as out:
        out.write(body.encode())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
