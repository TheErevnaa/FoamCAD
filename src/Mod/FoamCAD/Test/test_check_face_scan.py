# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2441: a GUI check must not read `obj.Shape.Faces[i]` inside a lambda (a `max(..., key=...)` over faces).

Each `Shape.Faces` rebuilds every face, so the key costs O(n) per call and the scan O(n^2): on the 2172-face pavilion
the block check's fixture spent 66-75 s (headless) on its GUI thread per fixture, and its three pavilion rows "hung".
"""
import ast
import unittest
import warnings
from pathlib import Path

TEST = Path(__file__).resolve().parent


def offenders(paths):
    found = []
    for path in paths:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Lambda):
                continue
            for inner in ast.walk(node.body):
                if isinstance(inner, ast.Subscript) and isinstance(inner.value, ast.Attribute) \
                        and inner.value.attr == "Faces" and isinstance(inner.value.value, ast.Attribute) \
                        and inner.value.value.attr == "Shape":
                    found.append("%s:%d" % (path.name, inner.lineno))
    return found


class CheckFaceScan(unittest.TestCase):
    def test_no_per_key_faces_rebuild(self):
        # GUI checks run on the GUI thread, where the cost is a hang; native checks only pay time.
        paths = sorted(TEST.glob("*_gui_check.py")) + sorted(TEST.glob("*_evidence.py"))
        self.assertEqual(offenders(paths), [], "hoist `faces = obj.Shape.Faces` out of the lambda")

    def test_finds_the_planted_pattern(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / "planted_check.py"
            bad.write_text("top = max(range(9), key=lambda i: body.Shape.Faces[i].CenterOfMass.z)\n"
                           "faces = body.Shape.Faces\nok = max(range(9), key=lambda i: faces[i].Area)\n",
                           encoding="utf-8")
            self.assertEqual(offenders([bad]), ["planted_check.py:1"])


if __name__ == "__main__":
    unittest.main()
