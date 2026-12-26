"""Compose one proposed PR body. Only the visible gh command in /git pr can send it."""

import argparse
import json
import re
import subprocess
import sys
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


def read(path):
    return Path(path).read_bytes().decode("utf-8")


def snapshot(path):
    pr = json.loads(read(path))
    if pr["state"] != "OPEN" or not all(
        isinstance(pr[k], str) for k in FIELDS.split(",")
    ):
        raise ValueError("Expected a snapshot of an open pull request.")
    return pr


def check(path, url):
    before = snapshot(path)
    if url != before["url"] or not url.startswith("https://"):
        raise ValueError("The PR URL differs from the snapshot.")
    fresh = subprocess.check_output(["gh", "pr", "view", url, "--json", FIELDS])
    if json.loads(fresh) != before:
        raise ValueError(
            "The PR changed. Keep the proposal and reconcile a new snapshot."
        )


def sections(body):
    guide = GUIDE.search(body)
    verification = VERIFICATION.search(body)
    if any(
        body.count(mark) != int(bool(guide)) for mark in ("<!-- guide:", "<!-- /guide")
    ):
        raise ValueError("Ambiguous guide marks.")
    if guide and len(re.findall(r"^## Guide[ \t]*\r?$", body, re.MULTILINE)) != 1:
        raise ValueError("Ambiguous Guide heading.")
    if body.count("<!-- verify:") != int(bool(verification)):
        raise ValueError("Ambiguous verification marks.")
    if (
        verification
        and len(re.findall(r"^## Verification[ \t]*\r?$", body, re.MULTILINE)) != 1
    ):
        raise ValueError("Ambiguous Verification heading.")
    result = {"guide": guide.span() if guide else None, "verification": None}
    end = -1
    if verification:
        stop = re.search(
            r"^(?:#{1,2} |<!-- guide:)", body[verification.end() :], re.MULTILINE
        )
        limit = verification.end() + stop.start() if stop else len(body)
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
    data = body.encode()
    if len(data) > 65536:
        raise ValueError("The proposed body exceeds 65536 bytes.")
    with open(args.out, "xb") as out:
        out.write(data)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
