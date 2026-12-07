# SPDX-License-Identifier: LGPL-2.1-or-later
"""FT-1: the minimum solid-edit options Pad and Pocket expose (plan II.4, CR-01 item 7).

Plain CPython. The geometry behaviour of each option is proved by
`solid_ft1_check.py` (FoamCADCmd); this holds the contract around it: the facade
declares and types the keys, the end-condition enum offers the new conditions,
and the options panel builds exactly those facade params.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})


def _stub_foamcad():
    for name in ("FoamApp", "FoamGui"):
        if name in sys.modules:
            continue
        module = types.ModuleType(name)
        module.ActiveDocument = None
        module.Console = types.SimpleNamespace(
            PrintMessage=lambda *a, **k: None, PrintWarning=lambda *a, **k: None,
            PrintError=lambda *a, **k: None, PrintLog=lambda *a, **k: None)
        module.Version = lambda: ("1", "0", "0")
        module.addDocumentObserver = lambda *a, **k: None
        module.getMainWindow = lambda: None
        module.Selection = types.SimpleNamespace(getSelection=lambda: [])
        _STUBS.stubs[name] = module


_stub_foamcad()

with _STUBS:
    from foamcad.cad import partdesign  # noqa: E402
    from foamcad.facade.param_spec import SPEC  # noqa: E402
    from foamcad.facade.value_types import Enum  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

PAD_KEYS = {"thin", "thin_thickness", "thin_side", "up_to_vertex", "up_to_body", "up_to_offset",
            "taper2", "merge"}
POCKET_KEYS = {"thin", "thin_thickness", "thin_side", "up_to_vertex", "up_to_body", "up_to_offset",
               "taper2", "scope"}


class TestFacadeContract(unittest.TestCase):
    def test_pad_declares_the_ft1_keys(self):
        self.assertFalse(PAD_KEYS - set(SPEC["CAD.PAD"]), PAD_KEYS - set(SPEC["CAD.PAD"]))

    def test_pocket_declares_the_ft1_keys(self):
        self.assertFalse(POCKET_KEYS - set(SPEC["CAD.POCKET"]), POCKET_KEYS - set(SPEC["CAD.POCKET"]))

    def test_end_condition_offers_up_to_vertex_and_body(self):
        for op, kind in (("CAD.PAD", "pad"), ("CAD.POCKET", "pocket")):
            for end in ("up_to_vertex", "up_to_body"):
                self.assertIn(end, partdesign._TYPES[kind], (op, end))
            enum = SPEC[op]["end_condition"].type
            self.assertIsInstance(enum, Enum)

    def test_new_keys_take_the_body_path(self):
        for key, value in (("thin", True), ("up_to_vertex", "A.Vertex1"), ("up_to_body", "B"),
                           ("up_to_offset", 1), ("taper2", 1), ("merge", False), ("scope", ["B"])):
            ctx = types.SimpleNamespace(command=types.SimpleNamespace(params={key: value}))
            self.assertTrue(partdesign.wanted(ctx), key)


class TestPanel(unittest.TestCase):
    def setUp(self):
        from Gui import solid_options  # noqa: PLC0415
        self.so = solid_options

    def names(self, kind):
        return [f.name for f in self.so.fields(kind)]

    def test_pad_panel_has_every_option(self):
        names = self.names("pad")
        for want in ("length", "end_condition", "length2", "reversed", "symmetric", "taper", "taper2",
                     "thin", "thin_thickness", "thin_side", "up_to_offset", "merge", "direction", "start_offset"):
            self.assertIn(want, names)
        self.assertNotIn("body", names)  # P2.3: always a PartDesign Body

    def test_pocket_panel_has_every_option(self):
        names = self.names("pocket")
        for want in ("depth", "end_condition", "depth2", "reversed", "symmetric", "taper", "taper2",
                     "thin", "thin_thickness", "thin_side", "up_to_offset", "scope", "direction", "start_offset"):
            self.assertIn(want, names)
        self.assertNotIn("body", names)

    def test_end_conditions_include_vertex_and_body(self):
        self.assertIn("Up To Vertex", self.so.END_CONDITIONS)
        self.assertIn("Up To Body", self.so.END_CONDITIONS)

    def test_defaults_build_the_plain_request(self):
        values = {f.name: f.default for f in self.so.fields("pad")}
        payload = self.so.build_params("pad", values)
        self.assertEqual(payload["end_condition"], "dimension")
        for key in ("thin", "merge", "taper", "taper2", "up_to_offset", "scope"):
            self.assertNotIn(key, payload, key)

    def test_start_offset_and_direction_reach_the_facade(self):
        values = {f.name: f.default for f in self.so.fields("pad")}
        values.update(start_offset=3.0, direction="Z")
        payload = self.so.build_params("pad", values)
        self.assertEqual(payload["start_offset"], 3.0)
        self.assertEqual(payload["direction"], "Z")
        self.assertIs(payload["body"], True)
        values.update(start_offset=0.0, direction=self.so.PROFILE_NORMAL)
        payload = self.so.build_params("pad", values)
        self.assertNotIn("start_offset", payload)
        self.assertNotIn("direction", payload)

    def test_picked_edge_is_the_default_direction(self):
        # PLAN-021 3A: the picked edge fills the Direction reference pick box (re-pickable in the tool).
        fields = {f.name: f for f in self.so.fields("pocket", "Rail.Edge3")}
        self.assertEqual(fields["direction"].default, self.so.REFERENCE)
        self.assertEqual(fields["direction_ref"].kind, "pick")
        self.assertEqual(fields["direction_ref"].default, "Rail.Edge3")

    def test_direction_hidden_for_vertex_and_body_limits(self):
        values = {f.name: f.default for f in self.so.fields("pad")}
        self.assertIn("direction", self.so.visible_fields("pad", values))
        values["end_condition"] = "Up To Vertex"
        self.assertNotIn("direction", self.so.visible_fields("pad", values))

    def test_thin_and_merge_reach_the_facade(self):
        values = {f.name: f.default for f in self.so.fields("pad")}
        values.update(thin=True, thin_thickness=2.0, thin_side="Outside", merge=False)
        payload = self.so.build_params("pad", values)
        self.assertIs(payload["thin"], True)
        self.assertEqual(payload["thin_side"], "outside")
        self.assertIs(payload["merge"], False)

    def test_up_to_vertex_needs_a_picked_vertex(self):
        values = {f.name: f.default for f in self.so.fields("pocket")}
        values["end_condition"] = "Up To Vertex"
        with self.assertRaises(ValueError) as caught:
            self.so.build_params("pocket", values)
        self.assertIn("vertex", str(caught.exception).lower())
        payload = self.so.build_params("pocket", values, up_to_vertex="Roof.Vertex2")
        self.assertEqual(payload["up_to_vertex"], "Roof.Vertex2")

    def test_up_to_body_carries_the_picked_body(self):
        values = {f.name: f.default for f in self.so.fields("pad")}
        values["end_condition"] = "Up To Body"
        with self.assertRaises(ValueError):
            self.so.build_params("pad", values)
        payload = self.so.build_params("pad", values, up_to_body="Target")
        self.assertEqual(payload["up_to_body"], "Target")

    def test_visibility_follows_the_end_condition_and_thin(self):
        values = {f.name: f.default for f in self.so.fields("pad")}
        shown = self.so.visible_fields("pad", values)
        self.assertIn("length", shown)
        self.assertNotIn("length2", shown)
        self.assertNotIn("thin_thickness", shown)
        self.assertNotIn("taper2", shown)
        values.update(end_condition="Two Sides", thin=True)
        shown = self.so.visible_fields("pad", values)
        self.assertTrue({"length2", "taper2", "thin_thickness", "thin_side"} <= shown)
        values["end_condition"] = "Up To Body"
        self.assertIn("up_to_offset", self.so.visible_fields("pad", values))


class TestFlipArrow(unittest.TestCase):
    """FT-1: dragging the size arrow back past zero reverses the direction."""

    class _Box:
        def __init__(self, checked=False):
            self.checked = checked

        def setChecked(self, value):
            self.checked = bool(value)

        def isChecked(self):
            return self.checked

        def minimum(self):
            return 0.0001

    def owner(self, name="length", start=False):
        from Gui.options_host import OptionField  # noqa: PLC0415
        box = self._Box(start)
        dock = types.SimpleNamespace(_foamcad_fields={"reversed": (box, None), name: (self._Box(), None)})
        return types.SimpleNamespace(dock=dock, baseline=10.0, flip_start=start, name=name,
                                     fields={name: OptionField(name, "Length", default=10.0, minimum=0.0001)}), box

    def test_drag_below_zero_ticks_reverse_and_keeps_magnitude(self):
        from Gui import manipulator  # noqa: PLC0415
        owner, box = self.owner()
        value = manipulator.flip_through_zero(owner, -15.0, "mm", 0.0001)
        self.assertTrue(box.checked)
        self.assertAlmostEqual(value, 5.0)
        value = manipulator.flip_through_zero(owner, -4.0, "mm", 6.0)
        self.assertFalse(box.checked)
        self.assertAlmostEqual(value, 6.0)

    def test_drag_back_restores_the_starting_side(self):
        from Gui import manipulator  # noqa: PLC0415
        owner, box = self.owner(start=True)
        manipulator.flip_through_zero(owner, -15.0, "mm", 0.0001)
        self.assertFalse(box.checked)

    def test_other_fields_are_untouched(self):
        from Gui import manipulator  # noqa: PLC0415
        owner, box = self.owner(name="depth2")
        self.assertEqual(manipulator.flip_through_zero(owner, -50.0, "mm", 0.5), 0.5)
        self.assertFalse(box.checked)

class TestGp2Contract(unittest.TestCase):
    """Pad and Pocket open the Options card natively and mutate nothing until Apply (BUG-520, GP2)."""

    @staticmethod
    def _tree(name):
        import ast  # noqa: PLC0415
        return ast.parse((Path(__file__).resolve().parents[1] / "Gui" / name).read_text(encoding="utf-8"))

    def test_commands_open_the_panel_through_solid_options(self):
        import ast  # noqa: PLC0415
        commands = self._tree("commands.py")
        for owner, hook in (("Pad", "activate_pad"), ("Pocket", "activate_pocket")):
            cls = next(n for n in commands.body if isinstance(n, ast.ClassDef) and n.name == owner)
            method = next(m for m in cls.body if isinstance(m, ast.FunctionDef) and m.name == "Activated")
            names = {n.id for n in ast.walk(method) if isinstance(n, ast.Name)}
            self.assertIn(hook, names, owner)
        self.assertFalse((Path(__file__).resolve().parents[1] / "Gui" / "commands_solid.py").exists())

    def test_the_card_is_one_show_options_call_and_nothing_runs_before_apply(self):
        import ast  # noqa: PLC0415
        tree = self._tree("solid_options.py")
        activate = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_activate")
        shows = [n for n in ast.walk(activate) if isinstance(n, ast.Call)
                 and getattr(n.func, "id", "") == "show_options"]
        self.assertEqual(len(shows), 1)
        self.assertEqual(getattr(shows[0].args[3], "id", None), "apply")
        eager = [n for stmt in activate.body if not isinstance(stmt, ast.FunctionDef)
                 for n in ast.walk(stmt) if isinstance(n, ast.Call)
                 and getattr(n.func, "attr", "") in ("invoke", "preview", "execute")]
        self.assertEqual(eager, [], "opening the card must not run the operation")

    def test_the_size_field_is_prefilled(self):
        from Gui import solid_options  # noqa: PLC0415
        self.assertIn("length", {f.name for f in solid_options.fields("pad")})
        self.assertIn("depth", {f.name for f in solid_options.fields("pocket")})


if __name__ == "__main__":
    unittest.main()
