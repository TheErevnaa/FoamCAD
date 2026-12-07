# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3850 (dump crash-66932, Move on a large M1 face): an SoInput buffer must outlive SoDB.readAll.

pivy's ``SoInput.setBuffer(text)`` keeps a pointer into the Python str, it does not copy it. Passing a
temporary (``setBuffer(shape.writeInventor(...))``) freed the text before ``readAll`` read it: the dump
faults in memcpy (85 882 bytes) under ``SoDB_readAll`` called from Python, the stage-1 Pull/Move ghost
(Gui/preview.GhostView). A probe with a temporary read garbage ("Expected '{'; got EOF") where a kept
str read the scene. No ``setBuffer`` call may take a call expression as its argument.
"""
import ast
import unittest
from pathlib import Path

MOD = Path(__file__).resolve().parents[2]
FILES = sorted((MOD / "FoamCAD").rglob("*.py")) + [MOD / "Draft" / "draftguitools" / "gui_trackers.py"]


def temporaries(path):
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, OSError):
        return []
    return [node.lineno for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "setBuffer" and node.args and isinstance(node.args[0], ast.Call)]


class SoInputBufferLifetime(unittest.TestCase):
    def test_no_temporary_buffer(self):
        found = {str(p.relative_to(MOD)): lines for p in FILES if "Test" not in p.parts
                 for lines in [temporaries(p)] if lines}
        self.assertEqual(found, {})

    def test_the_check_sees_a_temporary(self):
        tree_text = "reader.setBuffer(shape.writeInventor())\n"
        tmp = Path(__file__).with_name("_p27_soinput_probe.txt")
        try:
            tmp.write_text(tree_text, encoding="utf-8")
            self.assertEqual(temporaries(tmp), [1])
        finally:
            tmp.unlink()


if __name__ == "__main__":
    unittest.main()
