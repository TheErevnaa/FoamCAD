"""PLAN-029 lane D, BUG-4038: a double-click on a link array opens Edit Link Array (plain CPython)."""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class _Command:
    pass


def _array(array_type="ortho"):
    proxy = types.SimpleNamespace(Type="Array", use_link=True)
    return types.SimpleNamespace(Proxy=proxy, ArrayType=array_type, Label="Grid", Name="Grid")


class LinkArrayEditorTests(unittest.TestCase):
    def setUp(self):
        fake_fc = types.ModuleType("FoamApp")
        fake_fc.GuiUp = False
        fake_fc.Console = types.SimpleNamespace(PrintWarning=lambda *_: None, PrintLog=lambda *_: None)
        fake_commands = types.ModuleType("Gui.commands")
        for name in ("_named", "_picked_refs", "circular_axis_refs", "circular_centre_param", "invoke", "preview",
                     "shapes_centroid", "straight_refs", "LateCentroid"):
            setattr(fake_commands, name, lambda *a, **k: None)
        fake_commands.CIRCULAR_WORLD_AXES = ("X", "Y", "Z")
        fake_commands._SelectionCommand = _Command
        fake_statusbar = types.ModuleType("Gui.statusbar")
        fake_statusbar.user_error = fake_statusbar.user_warning = lambda *_: None
        modules = patch_modules({"FoamApp": fake_fc, "FoamGui": types.ModuleType("FoamGui"),
                                 "Gui.commands": fake_commands, "Gui.statusbar": fake_statusbar})
        modules.start()
        self.addCleanup(modules.stop)
        names = ("Gui.commands_link_array", "Gui.feature_edit")
        for name in names:
            sys.modules.pop(name, None)
        self.addCleanup(lambda: [sys.modules.pop(name, None) for name in names])
        self.fe = importlib.import_module("Gui.feature_edit")
        self.tool = importlib.import_module("Gui.commands_link_array")

    def test_a_link_array_double_click_opens_the_edit_form(self):
        for array_type in ("ortho", "polar"):
            obj = _array(array_type)
            entry = self.fe.registered_editor(obj)
            self.assertIsNotNone(entry, array_type)
            self.assertIs(entry.panel, self.tool.open_link_array_edit)
            self.assertTrue(self.fe.opens_on_double_click(obj))

    def test_the_creating_record_does_not_hide_the_editor(self):
        obj = _array()
        obj.Operation, obj.Params = "CAD.PATTERN.LINK_LINEAR", '{"params": {"count": 3}}'
        self.assertIs(self.fe.registered_editor(obj).panel, self.tool.open_link_array_edit)

    def test_an_instance_pick_selects_the_array_not_its_source(self):
        array = _array()
        entry = types.SimpleNamespace(Object=array, SubElementNames=("2.Face1", "3.Edge4"))
        self.assertEqual(self.tool.array_in_selection([entry]), (array, ["2.Face1", "3.Edge4"]))
        whole = types.SimpleNamespace(Object=array, SubElementNames=())
        self.assertEqual(self.tool.array_in_selection([whole]), (array, []))
        part = types.SimpleNamespace(Document=types.SimpleNamespace(getObject={"Grid": array}.get))
        nested = types.SimpleNamespace(Object=part, SubElementNames=("Grid.1.Face6",))
        self.assertEqual(self.tool.array_in_selection([nested]), (array, ["1.Face6"]))
        other = types.SimpleNamespace(Object=part, SubElementNames=("Face1",))
        self.assertEqual(self.tool.array_in_selection([other]), (None, []))

    def test_other_objects_keep_their_own_double_click(self):
        plain = types.SimpleNamespace(Proxy=types.SimpleNamespace(Type="Array", use_link=False), ArrayType="ortho")
        self.assertIsNone(self.fe.registered_editor(plain))
        self.assertIsNone(self.fe.registered_editor(types.SimpleNamespace()))


if __name__ == "__main__":
    unittest.main()
