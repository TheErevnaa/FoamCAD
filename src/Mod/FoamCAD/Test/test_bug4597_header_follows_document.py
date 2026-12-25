# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4597: the Structure tree's assembly header ("2 selected · AuditAssembly") kept the other document's
selection after another document was activated: it refreshed only on a tree row selection change, and switching
documents changes none. It now refreshes when another view becomes active.
"""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import assembly_tree  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

SOURCE = Path(__file__).resolve().parents[1] / "Gui" / "assembly_tree.py"


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in self.slots:
            slot(*args)


class _Timer:
    def __init__(self, gone=False):
        self.started, self.gone = 0, gone

    def start(self):
        if self.gone:
            raise RuntimeError("Internal C++ object already deleted.")
        self.started += 1


class HeaderFollowsDocument(unittest.TestCase):
    def setUp(self):
        self.mdi = types.SimpleNamespace(subWindowActivated=_Signal())
        self.widgets = types.SimpleNamespace(QMdiArea=object())
        self.window = types.SimpleNamespace(findChild=lambda kind: self.mdi if kind is self.widgets.QMdiArea
                                            else None)

    def test_activating_another_document_refreshes_the_header(self):
        timer = _Timer()
        self.assertTrue(assembly_tree.follow_active_document(self.window, timer, self.widgets))
        self.mdi.subWindowActivated.emit(object())
        self.assertEqual(timer.started, 1)

    def test_a_closed_tree_page_is_ignored(self):
        assembly_tree.follow_active_document(self.window, _Timer(gone=True), self.widgets)
        self.mdi.subWindowActivated.emit(None)

    def test_the_tree_page_installs_it(self):
        source = SOURCE.read_text(encoding="utf-8")
        body = source[source.index("def install_toolbar("):]
        self.assertIn("follow_active_document(FoamGui.getMainWindow(), pending, QtWidgets)", body)


class EscapeInTheTree(unittest.TestCase):  # M7 D-B057-2: Esc in the tree did not leave the active assembly
    def test_escape_leaves_an_active_assembly_without_a_task(self):
        leaves = assembly_tree.escape_leaves_assembly
        self.assertTrue(leaves("Assembly::AssemblyObject", None))
        self.assertFalse(leaves("Assembly::AssemblyObject", object()))  # a task closes first
        self.assertFalse(leaves("Assembly::AssemblyObject", None, False))  # LeaveEditWithEscape off
        self.assertFalse(leaves("Sketcher::SketchObject", None))
        self.assertFalse(leaves("", None))
        self.assertIn("tree.installEventFilter(adapter)", SOURCE.read_text(encoding="utf-8"))

    def test_the_assembly_in_edit_is_asked_itself(self):  # BUG-5041: getInEdit() gives an assembly without .Object
        def assembly(name, in_edit):
            return types.SimpleNamespace(Name=name, ViewObject=types.SimpleNamespace(isInEditMode=lambda: in_edit))
        idle, active = assembly("Idle", False), assembly("Active", True)
        self.assertTrue(assembly_tree._active_prefix(active))
        self.assertFalse(assembly_tree._active_prefix(idle))
        self.assertFalse(assembly_tree._active_prefix(types.SimpleNamespace(Name="Headless", ViewObject=None)))


if __name__ == "__main__":
    unittest.main()
