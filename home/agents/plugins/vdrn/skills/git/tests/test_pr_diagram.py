import itertools
import json
from pathlib import Path
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET


HERE = Path(__file__).resolve().parent
CLI = HERE.parent / "pr-diagram.py"


def render(raw):
    return subprocess.check_output([sys.executable, CLI], input=raw)


class DiagramTests(unittest.TestCase):
    def test_approved_diagrams(self):
        for name in ("pr192", "skip"):
            with self.subTest(name=name):
                fixture = HERE / "fixtures" / name
                actual = render(fixture.with_suffix(".json").read_bytes())
                self.assertEqual(actual, fixture.with_suffix(".svg").read_bytes())

    def test_blocked_sibling_bypasses_have_no_shared_strokes(self):
        names = ["API", "Peer", "Worker", "Audit", "Log"]
        calls = [("API", "Worker"), ("Worker", "Audit"), ("Audit", "Log"),
                 ("API", "Audit"), ("API", "Log")]
        spec = {"title": "Blocked sibling bypasses", "modules": dict.fromkeys(names, []),
                "calls": [[a, "wait", b] for a, b in calls]}
        root = ET.fromstring(render(json.dumps(spec).encode()))
        paths = [[tuple(map(float, xy.split(","))) for xy in line.get("points").split()]
                 for line in root.findall("{*}polyline")]
        self.assertEqual(len(paths), len(calls))
        for a, b in itertools.combinations(paths, 2):
            for u, v in zip(a, a[1:]):
                for w, z in zip(b, b[1:]):
                    for axis in (0, 1):
                        if u[axis] == v[axis] == w[axis] == z[axis]:
                            j = 1 - axis
                            shared = min(max(u[j], v[j]), max(w[j], z[j])) - max(min(u[j], v[j]), min(w[j], z[j]))
                            self.assertLessEqual(shared, 0, (a, b))


if __name__ == "__main__":
    unittest.main()
