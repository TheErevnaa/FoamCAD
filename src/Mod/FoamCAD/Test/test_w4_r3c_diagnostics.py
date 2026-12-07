# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2075 (PLAN-015 W4 R3-C): the native watcher output is per process, not one shared %TEMP% file."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util
import os
import sys
import unittest
from pathlib import Path

GUI = Path(__file__).resolve().parent.parent / "Gui"
spec = importlib.util.spec_from_file_location("r3c_stall_monitor", GUI / "stall_monitor.py")
stall_monitor = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = stall_monitor  # test-hygiene-ok: registers the real module it has just loaded from its file under a private name, as an import would
spec.loader.exec_module(stall_monitor)


class TestNativeBase(unittest.TestCase):
    def test_default_base_carries_the_pid(self):
        base = stall_monitor.native_base("")
        self.assertTrue(os.path.basename(base).endswith("-%d" % os.getpid()), base)
        self.assertNotEqual(os.path.basename(base), "foamcad-stall")

    def test_explicit_log_path_is_kept(self):
        self.assertEqual(stall_monitor.native_base(r"C:\x\session.stall"), r"C:\x\session.stall")

    def test_start_uses_the_helper(self):
        source = (GUI / "stall_monitor.py").read_text("utf-8")
        self.assertIn("native_base(self.log_path)", source)
        self.assertNotIn('"foamcad-stall")', source)


class _Item:
    """A native-tree row: records what is written to it."""

    def __init__(self, text0, text2=""):
        self.texts = {0: text0, 2: text2}
        self.fg, self.tip = "orig-brush", "orig-tip"

    def text(self, column):
        return self.texts.get(column, "")

    def foreground(self, column):
        return self.fg

    def setForeground(self, column, brush):
        self.fg = brush

    def setToolTip(self, column, tip):
        self.tip = tip

    def toolTip(self, column):
        return self.tip


class _FreedItem(_Item):
    """The wrapper of a row the native tree deleted: PySide cannot tell, any access is a use after free."""

    def setForeground(self, column, brush):
        raise AssertionError("setForeground on a deleted native row (use after free)")

    def setToolTip(self, column, tip):
        raise AssertionError("setToolTip on a deleted native row (use after free)")


class _Tree:
    def __init__(self, items):
        self.items = list(items)


class _Iterator:
    def __init__(self, tree):
        self._items, self._at = tree.items, 0

    def value(self):
        return self._items[self._at] if self._at < len(self._items) else None

    def __iadd__(self, _step):
        self._at += 1
        return self


class TestOffenderRowsAreNotKept(unittest.TestCase):
    """BUG-2076/BUG-1823: clear_offenders wrote into rows the native tree had already freed."""

    def test_clear_after_the_tree_was_rebuilt_touches_only_live_rows(self):
        import types
        from unittest import mock

        fake_qt = types.SimpleNamespace(QTreeWidgetItemIterator=_Iterator)
        fake_gui = types.SimpleNamespace(QBrush=lambda color: ("brush", color), QColor=lambda name: name)
        stubs = {"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui"),
                 "PySide": types.SimpleNamespace(QtGui=fake_gui)}
        sys.path.insert(0, str(GUI.parent))
        try:
            with patch_modules(stubs):
                import Gui.assembly_tree as tree_module  # noqa: PLC0415
                import Gui.assembly_ui as ui_module  # noqa: PLC0415

                old_a, old_b = _Item("JointA", "jointa"), _Item("Other")
                tree = _Tree([old_a, old_b])
                with mock.patch.object(ui_module, "qt", lambda: (None, fake_qt)):
                    tree_module._PANELS[:] = [(tree, object())]
                    tree_module._MARKED.clear()
                    self.assertEqual(tree_module.mark_offenders(["JointA"], "conflict"), 1)
                    self.assertEqual(len(tree_module._MARKED), 1)
                    self.assertEqual(old_a.tip, "conflict")
                    for entry in tree_module._MARKED:
                        self.assertFalse(any(isinstance(part, _Item) for part in entry), "a row object is kept")
                    # the document closes: the native tree frees the rows and builds new ones
                    old_a.__class__ = old_b.__class__ = _FreedItem
                    live_a, live_b = _Item("JointA", "jointa"), _Item("Other")
                    live_a.fg, live_a.tip = "red", "conflict"
                    tree.items = [live_a, live_b]
                    tree_module.clear_offenders()
                    self.assertEqual(tree_module._MARKED, [])
                    self.assertEqual((live_a.fg, live_a.tip), ("orig-brush", "orig-tip"))
                    self.assertEqual((live_b.fg, live_b.tip), ("orig-brush", "orig-tip"))
                    tree_module._PANELS[:] = []
        finally:
            sys.path.remove(str(GUI.parent))


if __name__ == "__main__":
    unittest.main()
