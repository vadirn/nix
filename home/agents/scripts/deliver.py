#!/usr/bin/env python3
"""Hand an assigned draft to this Mac's delivery worker, from Claude Code or Codex.

deliver assign FILE    queue the assignment in FILE, then say whether it was accepted
deliver status [REF]   show each assignment and what it waits for
deliver withdraw REF   stop an assignment and free its checkout
deliver retry REF      try again once the cause of a wait is gone
deliver prompt CLIENT  a hook: note that a person sent a prompt
deliver work           the background job
"""

import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

HOME = Path.home()
INBOX = HOME / ".cache/deliver/inbox"
STATE = HOME / "Library/Application Support/Deliver"
DATABASE = HOME / "Library/Application Support/Bloody PRs/delivery.sqlite"
SESSIONS = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID"}
KEEP = 30 * 86400

# Both clients also send these through the prompt hook. No person wrote them.
AGENTS = re.compile(
    r"<(relay|wake|task-notification|project_claude_message|cross-session-message"
    r"|side-sessions-event|ci-monitor-event|teammate-message)\b"
    r"|\[SYSTEM NOTIFICATION|<<autonomous-loop|Continue from where you left off\."
    r"|Another Claude session sent a message"
    r"|This is an app-generated request|\[Artifact comment sent to Claude\]"
    r"|(Task|Background) \(from the session that started this one\)"
    r"|This session is being continued from a previous conversation"
)
BLOCK = re.compile(r"\s*<([a-z][\w-]*)\b[^>]*>.*?</\1\s*>", re.S)
PERSON = {"send_user_message_question_reply", "create-pr-command", "pasted_content"}


def from_person(prompt):
    """Drop the blocks a client puts before the person's words, then see what is left."""
    rest = prompt
    while True:
        if AGENTS.match(rest.lstrip()):
            return False
        block = BLOCK.match(rest)
        if not block:
            break
        if block[1] in PERSON:
            return True
        rest = rest[block.end() :]
    rest = rest.strip()
    return bool(rest) and not re.match(r"<[a-z][\w-]*\b", rest)


def private(folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.stat().st_mode & 0o077:
        folder.chmod(0o700)
    return folder


def record_prompt(client, event, state=STATE, now=None):
    session, prompt = event.get("session_id"), event.get("prompt")
    if (
        client not in SESSIONS
        or event.get("agent_id")
        or not isinstance(session, str)
        or not isinstance(prompt, str)
        or not from_person(prompt)
    ):
        return False
    now = time.time() if now is None else now
    digest = hashlib.sha256(prompt.encode()).hexdigest()
    with closing(sqlite3.connect(private(state) / "prompts.sqlite", timeout=3)) as db:
        with db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS prompt(client TEXT,session TEXT,digest TEXT,at REAL)"
            )
            db.execute("DELETE FROM prompt WHERE at<?", (now - KEEP,))
            db.execute(
                "INSERT INTO prompt VALUES(?,?,?,?)", (client, session, digest, now)
            )
    return True


def latest_prompt(client, session, before, state=STATE):
    """The person's last prompt in that chat, as one stable ID."""
    path = state / "prompts.sqlite"
    if not path.exists():
        return None
    with closing(sqlite3.connect(path, timeout=5)) as db:
        row = db.execute(
            "SELECT digest,at FROM prompt WHERE client=? AND session=? AND at<=? ORDER BY at DESC",
            (client, session, before),
        ).fetchone()
    return f"{client}:{session}:{row[1]:.3f}:{row[0][:16]}" if row else None


def caller():
    for client in ("codex", "claude"):
        if session := os.environ.get(SESSIONS[client]):
            return client, session
    raise SystemExit("Run deliver from a Claude Code or Codex chat.")


def send(request, inbox=INBOX):
    client, session = caller()
    request |= {
        "id": uuid4().hex,
        "client": client,
        "session": session,
        "at": time.time(),
    }
    private(inbox)
    partial = inbox / f".{request['id']}"
    partial.write_text(json.dumps(request))
    partial.rename(inbox / f"{request['id']}.json")
    return request["id"]


def read(sql, *values, database=DATABASE):
    if not database.exists():
        return []
    try:
        with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute(sql, values)]
    except sqlite3.OperationalError as error:
        if "no such table" in str(error):
            return []
        raise


def await_answer(key, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        for row in read("SELECT * FROM delivery_request WHERE id=?", key):
            print(row["answer"])
            return 0 if row["accepted"] else 1
        time.sleep(0.5)
    print("Queued. The background job has not picked it up yet. See `deliver status`.")
    return 0


def status(ref=None):
    for row in read("SELECT note FROM delivery_worker WHERE note IS NOT NULL"):
        print("The worker is waiting:", row["note"])
    rows = read(
        """SELECT j.*,c.phase,c.binding FROM delivery_job j JOIN claim c USING(ref)
        ORDER BY j.rowid DESC LIMIT 20"""
    )
    for row in rows:
        if ref and row["ref"] != ref:
            continue
        snap = json.loads(row["binding"])
        place = f"{snap['repository']} {snap['branch']}"
        if snap["pr"]:
            place += f" https://github.com/{snap['repository']}/pull/{snap['pr']}"
        state = (
            "withdrawn"
            if row["phase"] == "cancelled"
            else "waiting for you: " + row["attention"]
            if row["attention"]
            else "finished: " + row["outcome"]
            if row["outcome"]
            else "in progress"
        )
        print(f"{row['ref']}  {place}\n  {state}")
        # Without a reference this matches no check, so the list stays short.
        for check in read(
            "SELECT name,state,receipt FROM required_check WHERE ref=? ORDER BY name",
            ref,
        ):
            receipt = json.loads(check["receipt"] or "{}")
            print(f"  {check['name']}: {check['state']}. {receipt.get('summary', '')}")
    return 0


def main(argv):
    if argv[:1] == ["prompt"] and len(argv) == 2:
        # A hook must never disturb the chat, so every failure stays silent here.
        # The worker then refuses the assignment, because no prompt is on record.
        try:
            record_prompt(argv[1], json.load(sys.stdin))
        except Exception:  # noqa: BLE001
            pass
        return 0
    if argv == ["work"]:
        from delivery_worker import main as work

        return work()
    if argv[:1] == ["status"] and len(argv) <= 2:
        return status(*argv[1:])
    if argv[:1] == ["assign"] and len(argv) == 2:
        request = json.loads(Path(argv[1]).read_text())
        return await_answer(send(request | {"action": "assign"}))
    if argv[:1] in (["withdraw"], ["retry"]) and len(argv) == 2:
        return await_answer(send({"action": argv[0], "ref": argv[1]}))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
