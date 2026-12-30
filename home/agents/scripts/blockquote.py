"""CRUX-36. Only the worker's offline browser can attest to these four renders."""

import hashlib
import json
import math
import os
import stat
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from draft_preparation import require

HERE = Path(__file__).resolve().parents[1] / "delivery/blockquote"
WORK = "CRUX-36"
NAME = "blockquotes"
RULE = {"run": ["bun", "./crux-visual.ts"], "visual": WORK}
CASES = {
    f"{surface}/{scheme}": f"A visible line and indent distinguish quoted text in the {place} in {scheme} mode"
    for scheme in ("light", "dark")
    for surface, place in (("body", "item body"), ("log", "log entry"))
}
CONDITIONS = [{"kind": "visual", "text": text, "extra": []} for text in CASES.values()]


def validate(work, rules, spec):
    """Also check saved plans. Older workers let a JUnit test claim a render."""
    checks = spec["checks"]
    for entry in checks.values():
        require(
            all(p["method"] != "render" for p in entry.get("proofs", [])),
            "Only the worker's browser can supply render evidence",
        )
    visual = [c for c in spec["conditions"] if c["kind"] == "visual"]
    if work != WORK:
        require(not visual and NAME not in checks, "Unsupported visual assignment")
        return
    require(
        rules.get("checks", {}).get(NAME) == RULE
        and rules.get("install") == spec["install"],
        "No approved CRUX-36 visual check for this repository",
    )
    require(
        visual == CONDITIONS and checks.get(NAME) == {"rule": RULE},
        "Reassign CRUX-36 with the four worker-owned visual conditions",
    )


def page(room):
    """Read a bounded, regular file directly under the private check directory."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(room / "page.json", flags), "rb") as file:
        require(stat.S_ISREG(os.fstat(file.fileno()).st_mode), "Expected a static page")
        data = file.read(2_000_001)
    require(len(data) <= 2_000_000, "Static page exceeds 2 MB")
    content = json.loads(data)
    require(
        isinstance(content, dict)
        and set(content) == {"head", "body", "css"}
        and all(isinstance(v, str) and v for v in content.values()),
        "Incomplete static page",
    )
    return data


def observations(rows, head, images):
    require(
        isinstance(rows, dict) and set(rows) == set(CASES),
        "Incomplete visual measurements",
    )
    proof = []
    for case, condition in CASES.items():
        row = rows[case]
        require(
            isinstance(row, dict)
            and all(
                type(row.get(k)) in (int, float) and math.isfinite(row[k])
                for k in ("indent", "contrast")
            )
            and all(type(row.get(k)) is bool for k in ("aligned", "visible", "fits")),
            f"Missing measurement for {case}",
        )
        indent, ratio = row["indent"], row["contrast"]
        faults = [k for k in ("aligned", "visible", "fits") if not row[k]]
        image = images[case.split("/")[1]]
        if ratio < 3:
            faults.append("contrast")
        if indent < 8:
            faults.append("indent")
        detail = f"{case} · indent {indent:g}px · line contrast {ratio:.2f} to 1"
        if faults:
            detail += " · failed " + ", ".join(faults)
        proof.append(
            {
                "condition": condition,
                "method": "render",
                "head": head,
                "test": "Quotation between plain paragraphs",
                "input": case,
                "outcome": "refuted" if faults else "supported",
                "detail": f"{detail} · {image}.png",
            }
        )
    return proof


def inspect(data, head, state, tools):
    """The candidate copy is gone. Only static bytes enter a fresh browser profile."""
    with TemporaryDirectory(dir=state, prefix="browser.") as tmp:
        folder = Path(tmp).resolve()
        result = subprocess.run(
            ["/opt/homebrew/bin/node", str(HERE / "inspect.mjs")],
            cwd=folder,
            env={
                "PATH": tools,
                "HOME": str(folder),
                "TMPDIR": str(folder),
                "PLAYWRIGHT_BROWSERS_PATH": str(
                    Path.home() / "Library/Caches/ms-playwright"
                ),
            },
            input=data,
            capture_output=True,
            timeout=60,
            check=False,
        )
        if result.returncode:
            error = result.stderr.decode(errors="replace").splitlines()
            reason = next(
                (line for line in error if "Error:" in line), "Browser unavailable"
            )
            raise ValueError("Visual inspection failed. " + reason[:240])
        report = json.loads(result.stdout)
        require(
            isinstance(report, dict) and isinstance(report.get("version"), str),
            "Missing browser version",
        )
        images = {}
        for scheme in ("light", "dark"):
            png = (folder / f"{scheme}.png").read_bytes()
            require(png.startswith(b"\x89PNG\r\n\x1a\n"), "Missing screenshot")
            images[scheme] = hashlib.sha256(png).hexdigest()
        proof = observations(report.get("results"), head, images)
        renders = state / "renders"
        renders.mkdir(mode=0o700, exist_ok=True)
        for scheme, digest in images.items():
            (folder / f"{scheme}.png").replace(renders / f"{digest}.png")
        return report["version"], proof
