"""One host wake advances one saved SDLC stage. Only the daemon opens its store."""

import hashlib
import json
import subprocess
from dataclasses import replace
from pathlib import Path

import draft_preparation as prep
from delivery_guard import checkout_id, encode, write
from draft_preparation import require
from independent_review import review_receipt

MAX_SUBMISSIONS = 3
NO_REPLY = "no reply, check the saved submission before another attempt"


def client(*args, body=None):
    result = subprocess.run(
        ["trinket-next", *args, "--json"],
        input=body,
        text=True,
        capture_output=True,
        timeout=25,
        check=True,
    )
    return json.loads(result.stdout)


def identity(ref, current, policy, stage):
    target = current.pr or [checkout_id(current.checkout), current.branch]
    fields = [
        ref,
        current.repository,
        target,
        current.base,
        current.head,
        policy,
        stage,
    ]
    return hashlib.sha256(
        json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def remember(db, ref, current, stage, request):
    key = identity(ref, current, request["policy"], stage)
    body = json.dumps(request, sort_keys=True, separators=(",", ":"))
    db.execute(
        """INSERT INTO delivery_stage(key,ref,binding,stage,body)
        VALUES(?,?,?,?,?) ON CONFLICT(key) DO NOTHING""",
        (key, ref, encode(current), stage, body),
    )
    row = db.execute(
        "SELECT body,binding FROM delivery_stage WHERE key=?", (key,)
    ).fetchone()
    require(
        row["body"] == body and row["binding"] == encode(current),
        "different request for this stage",
    )
    return key


def enqueue(host, ref, actor, current, draft, *, host_allowed):
    require(host_allowed is True, "host refused")
    request, grant, _ = prep.preparation_request(host, ref, actor, current, draft)
    with write(host.path) as db:
        require(prep.authority(db, ref, actor, current) == grant, "assignment changed")
        db.execute("""CREATE TABLE IF NOT EXISTS delivery_stage(
            key TEXT PRIMARY KEY,ref TEXT NOT NULL,binding TEXT NOT NULL,stage TEXT NOT NULL,
            body TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,run INTEGER,
            successor TEXT, stopped TEXT, UNIQUE(ref,stage,binding))""")
        return remember(db, ref, current, "prepare", request)


def unfinished(host):
    with write(host.path) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='delivery_stage'"
        ).fetchone():
            return []
        return [
            r[0]
            for r in db.execute(
                """SELECT key FROM delivery_stage JOIN claim USING(ref)
            WHERE successor IS NULL AND stopped IS NULL
            AND phase NOT IN ('cancelled','checks-only')"""
            )
        ]


def authorized(db, row, actor, current):
    claim = db.execute("SELECT * FROM claim WHERE ref=?", (row["ref"],)).fetchone()
    require(claim and claim["phase"] != "cancelled", "withdrawn")
    require(claim["phase"] != "checks-only", "publication withdrawn")
    grant = json.loads(claim["authority"])
    require(
        grant["principal"] == actor and grant["scope"] == "draft", "different owner"
    )
    request = json.loads(row["body"])
    require(
        request["policy"]["version"] == grant["policy"]
        and request["policy"]["build"] == grant["plan"]["build"],
        "changed policy",
    )
    require(
        claim["binding"] == encode(current)
        and claim["checkout"] == checkout_id(current.checkout),
        "stale binding",
    )
    expected = replace(current, pr=None) if row["stage"] == "prepare" else current
    require(
        row["binding"] == encode(expected)
        and row["key"]
        == identity(row["ref"], expected, request["policy"], row["stage"]),
        "wrong completion",
    )
    return claim


def stop(host, key, reason):
    with write(host.path) as db:
        db.execute(
            "UPDATE delivery_stage SET stopped=? WHERE key=? AND successor IS NULL",
            (reason, key),
        )
    raise ValueError(reason)


def ask(host, key, invoke, request, *args, **options):
    """Exit 2 is a refusal that repeating cannot change. Any other failure can be retried."""
    try:
        return invoke(*args, **options)
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 2:
            stop(host, key, f"{request} refused, reconcile with the owner")
        raise


def receipt(host, row, actor, current, invoke):
    key, stage, run = row["key"], row["stage"], row["run"]
    request = json.loads(row["body"])
    workflow, output = (
        ("sdlc.prepare", "preparation")
        if stage == "prepare"
        else ("sdlc.review", "review")
    )
    if run is None:
        with write(host.path) as db:
            authorized(db, row, actor, current)
            reserved = db.execute(
                """UPDATE delivery_stage SET attempts=attempts+1
                WHERE key=? AND run IS NULL AND successor IS NULL AND stopped IS NULL AND attempts<?""",
                (key, MAX_SUBMISSIONS),
            ).rowcount
            if not reserved:
                db.execute(
                    """UPDATE delivery_stage SET stopped=?
                    WHERE key=? AND run IS NULL AND successor IS NULL AND stopped IS NULL""",
                    (NO_REPLY, key),
                )
        require(reserved, NO_REPLY)
        response = ask(
            host,
            key,
            invoke,
            "submission",
            "run",
            workflow,
            "-",
            "--key",
            key,
            "--package-hash",
            request["policy"]["build"],
            body=row["body"],
        )
        result = response["run"]
        run = result["id"]
        require(
            type(run) is int and run > 0 and result["pipeline"] == workflow, "wrong run"
        )
        with write(host.path) as db:
            changed = db.execute(
                """UPDATE delivery_stage SET run=?, stopped=NULLIF(stopped,?)
                WHERE key=? AND (run IS NULL OR run=?)""",
                (run, NO_REPLY, key, run),
            )
            require(changed.rowcount, "conflicting run receipt")
        return None
    response = ask(host, key, invoke, "status read", "show", str(run))
    result = response["run"]
    require(result["id"] == run and result["pipeline"] == workflow, "wrong run")
    if result.get("asks"):
        stop(host, key, "run needs owner attention")
    if result["status"] == "running":
        return None
    if result["status"] != "finished":
        stop(host, key, result.get("error") or "run stopped")
    return prep.read_result(workflow, request, output, response)[0]


def publish_once(host, row, actor, current, packet, readback, publish, directory):
    ref = row["ref"]
    require(
        packet["run"] == row["run"] and packet["status"] == "prepared",
        "blocked preparation",
    )
    back = readback()
    with write(host.path) as db:
        phase = authorized(db, row, actor, current)["phase"]
    if phase == "draft":
        require(back is None, "existing PR needs reconciliation")
        title, file = prep.for_publication(
            host, ref, actor, current, Path(directory), host_allowed=True
        )
        require(readback() is None, "destination changed before publication")
        require(
            prep.revision(current, packet["revision"]["baseBranch"])
            == packet["revision"],
            "stale revision",
        )
        with write(host.path) as db:
            require(
                authorized(db, row, actor, current)["phase"] == "prepared",
                "reservation lost",
            )
        publish(row["key"], title, file)
        back = readback()
    require(
        isinstance(back, dict) and back.get("state") == "OPEN",
        "uncertain publication, ask the owner",
    )
    if current.pr is None:
        verdict = host.attempt(
            ref,
            actor,
            current,
            "open-draft",
            host_allowed=True,
            pr_result=back.get("number"),
            readback=back,
        )
        require(verdict == "admit", verdict)
        current = replace(current, pr=back["number"])
    with write(host.path) as db:
        require(
            authorized(db, row, actor, current)["phase"] == "ready", "not reviewable"
        )
        require(
            host._draft_gate(db, ref, current, "request-review", None, back) is None,
            "draft mismatch",
        )
        binding = {name: packet[name] for name in ("scope", "revision", "policy")}
        binding.update(
            version=1,
            pr=current.pr,
            preparation=packet["run"],
            coverage="full",
            round=identity(ref, current, packet["policy"], "plan"),
        )
        key = remember(db, ref, current, "plan", binding | {"stage": "plan"})
        db.execute(
            "UPDATE delivery_stage SET successor=? WHERE key=?", (key, row["key"])
        )
        return key


def wake(
    host,
    key,
    actor,
    current,
    *,
    host_allowed,
    readback,
    publish,
    directory,
    review=None,
    invoke=client,
):
    """Use trusted live inputs. Return the next key, or None when this chain ends."""
    require(host_allowed is True, "host refused")
    with write(host.path) as db:
        row = db.execute("SELECT * FROM delivery_stage WHERE key=?", (key,)).fetchone()
        require(row, "unknown stage")
        claim = authorized(db, row, actor, current)
        require(not row["stopped"], row["stopped"])
        if row["successor"] is not None:
            return row["successor"] or None
    ref, stage, request = row["ref"], row["stage"], json.loads(row["body"])
    revision = request["revision"]

    def fresh():
        back = readback() if current.pr else None
        require(
            prep.revision(current, revision["baseBranch"]) == revision, "stale revision"
        )
        with write(host.path) as db:
            active = authorized(db, row, actor, current)
            if current.pr:
                require(
                    host._draft_gate(db, ref, current, "request-review", None, back)
                    is None,
                    "closed or changed draft",
                )
            return active, back

    claim, _ = fresh()
    packet = host.preparation(ref)
    if stage == "prepare" and packet and packet["status"] == "blocked":
        with write(host.path) as db:
            db.execute("UPDATE delivery_stage SET successor='' WHERE key=?", (key,))
        return None
    if stage == "prepare" and packet:
        return publish_once(
            host, row, actor, current, packet, readback, publish, directory
        )
    if stage == "plan":
        require(claim["phase"] == "ready", "reconcile the outstanding review")
        if review is None:
            return key
    if stage == "collect":
        require(
            claim["phase"] == "pending" and claim["reviewer"] == request["round"],
            "review reservation lost",
        )
    output = receipt(host, row, actor, current, invoke)
    if output is None:
        return key
    if stage == "prepare":
        inputs, grant, settled = prep.preparation_request(
            host, ref, actor, current, request["draft"]
        )
        require(inputs == request, "preparation inputs changed")
        packet = prep.validate_packet(request, output, row["run"])
        prep.save_preparation(
            host, ref, actor, current, request, packet, grant, settled
        )
        if packet["status"] == "blocked":
            with write(host.path) as db:
                db.execute("UPDATE delivery_stage SET successor='' WHERE key=?", (key,))
            return None
        return key

    binding = {
        name: value
        for name, value in request.items()
        if name not in {"stage", "reports", "links"}
    }
    require(output["binding"] == binding, "wrong review binding")
    if stage == "plan":
        require(output["prompt"].strip(), "empty review plan")
        _, back = fresh()
        verdict = host.attempt(
            ref,
            actor,
            current,
            "request-review",
            host_allowed=True,
            reviewer=key,
            readback=back,
        )
        require(verdict == "admit", verdict)
        active, _ = fresh()
        require(active["reviewer"] == key, "review reservation lost")
        result = review_receipt(review, current.checkout, output)
        reports = [
            {
                "producer": "guide",
                "id": str(i),
                "binding": binding,
                "status": "complete",
                "raw": g,
            }
            for i, g in enumerate(packet["findings"])
            if g["source"] == "guide"
        ]
        reports.append({**result, "producer": "codex", "id": key, "binding": binding})
        fresh()
        with write(host.path) as db:
            require(
                authorized(db, row, actor, current)["reviewer"] == key,
                "review reservation lost",
            )
            successor = remember(
                db,
                ref,
                current,
                "collect",
                binding | {"stage": "collect", "reports": reports},
            )
            db.execute(
                "UPDATE delivery_stage SET successor=? WHERE key=?", (successor, key)
            )
            return successor

    require(output["reviewer"] in {"gap", "findings", "clear"}, "wrong review result")
    fresh()
    with write(host.path) as db:
        require(
            authorized(db, row, actor, current)["reviewer"] == request["round"],
            "review reservation lost",
        )
        plan = db.execute(
            "SELECT run FROM delivery_stage WHERE key=?", (request["round"],)
        ).fetchone()
        result = output | {"run": row["run"], "planRun": plan["run"]}
        if db.execute(
            "UPDATE delivery_stage SET successor='' WHERE key=? AND successor IS NULL",
            (key,),
        ).rowcount:
            db.execute(
                "INSERT INTO independent_review VALUES(?,?)", (ref, json.dumps(result))
            )
    return None
