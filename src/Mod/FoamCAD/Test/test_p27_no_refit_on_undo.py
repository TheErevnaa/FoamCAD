"""BUG-3709 (owner decision D10): undo and redo leave the camera alone. No observer of them may fit the view."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

GUI = Path(__file__).resolve().parents[1] / "Gui"
FITS = {"fitAll", "fit_all", "viewSelection", "ViewFit", "ViewSelection", "Std_ViewFitAll", "Std_ViewFitSelection"}
SLOTS = {"slotUndoDocument", "slotRedoDocument"}


def _defines_slot(node):
    for item in node.body:
        if isinstance(item, ast.FunctionDef) and item.name in SLOTS:
            return True
        if isinstance(item, ast.Assign) and any(isinstance(t, ast.Name) and t.id in SLOTS for t in item.targets):
            return True
    return False


def _fits(node):
    for item in ast.walk(node):
        name = getattr(item, "attr", None) or getattr(item, "id", None) or getattr(item, "value", None)
        if isinstance(name, str) and name in FITS:
            yield name


class NoRefitOnUndo(unittest.TestCase):
    def test_no_undo_observer_fits_the_view(self):
        observers = []
        for path in sorted(GUI.glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ClassDef) and _defines_slot(node):
                    observers.append(node.name)
                    self.assertEqual(list(_fits(node)), [], "%s.%s fits the view" % (path.name, node.name))
        self.assertGreaterEqual(len(observers), 5)   # the check looks at something


if __name__ == "__main__":
    unittest.main()
