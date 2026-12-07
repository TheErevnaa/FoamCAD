# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-E: the plain-CPython parts of the option fixes (the kernel parts: p24_w4e_options_check.py).

BUG-2827 stand-alone drops, BUG-2833 is_suppressed, BUG-2841 planar refusal names its op and a fresh face
reference out of range, BUG-2972 relation lines above the fold, BUG-3023 Circular Pattern name default.
"""
import os
import re
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from foamcad.cad import partdesign  # noqa: E402
from foamcad.direct import stack  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402
from Gui import result_text  # noqa: E402

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _ctx(**params):
    return types.SimpleNamespace(command=types.SimpleNamespace(params=params, command_id="CAD.POCKET"))


class StandAloneDrops(unittest.TestCase):
    def test_symmetric_and_taper_route_to_the_body_path(self):
        self.assertTrue(partdesign.stand_alone_drops(_ctx(symmetric=True), "pocket"))
        self.assertTrue(partdesign.stand_alone_drops(_ctx(taper=Quantity(5.0, "deg")), "pocket"))
        self.assertTrue(partdesign.stand_alone_drops(_ctx(symmetric=True), "revolution"))
        self.assertTrue(partdesign.stand_alone_drops(_ctx(reversed=True), "revolution"))

    def test_plain_requests_keep_the_part_path(self):
        self.assertFalse(partdesign.stand_alone_drops(_ctx(), "pocket"))
        self.assertFalse(partdesign.stand_alone_drops(_ctx(taper=Quantity(0.0, "deg")), "pocket"))
        self.assertFalse(partdesign.stand_alone_drops(_ctx(reversed=True), "pocket"))  # Part pocket reads it
        self.assertFalse(partdesign.stand_alone_drops(_ctx(), "revolution"))


Cylinder = type("Cylinder", (), {})
Plane = type("Plane", (), {})  # the check reads the surface class name


class PlanarRefusal(unittest.TestCase):
    def test_names_the_asking_operation(self):
        face = types.SimpleNamespace(Surface=Cylinder())
        for op in ("DIRECT.MOVE.FACE", "DIRECT.SHELL", "DIRECT.PULL.UP_TO"):
            with self.assertRaises(stack.DirectEditError) as caught:
                stack._require_planar(face, "Face1", op)
            self.assertIn(f"{op} is certified for planar faces only", str(caught.exception))
        with self.assertRaises(stack.DirectEditError) as caught:
            stack._require_planar(face, "Face1")
        self.assertIn("DIRECT.PULL.PLANAR is certified", str(caught.exception))
        stack._require_planar(types.SimpleNamespace(Surface=Plane()), "Face1", "DIRECT.MOVE.FACE")

    def test_params_hint_still_matches(self):
        from foamcad.facade import params  # noqa: PLC0415
        text = ("DIRECT.MOVE.FACE: Face1 is a Cylinder, not a plane. DIRECT.MOVE.FACE is certified for planar "
                "faces only (artifact 1: geometry_class=analytic_solid).")
        self.assertIn("pick a planar face", params.add_next_action(text))

    def test_fresh_reference_out_of_range(self):
        shape = types.SimpleNamespace(Faces=[object()] * 6)
        with self.assertRaises(stack.DirectEditError) as caught:
            stack._resolve_faces(shape, ["Face99"])
        text = str(caught.exception)
        self.assertIn("Face99 not found", text)
        self.assertIn("6-face body", text)
        self.assertNotIn("predates", text)


class RelationLines(unittest.TestCase):
    def test_relations_read_above_the_fold(self):
        payload = {"artifacts": [{"kind": "feature_relations", "payload": {"relations": [
            {"relation": "RelA4", "label": "RelA4", "kind": "concentric", "members": ["ExA", "ExB"], "holds": True},
            {"relation": "Eq", "label": "Eq", "kind": "equal", "members": ["P1"], "holds": False, "why": "moved"}]}}]}
        lines = result_text.header_lines("List Relations", payload)
        self.assertEqual(lines[1], "2 feature relations")
        self.assertEqual(lines[2], "RelA4 (concentric): ExA, ExB - holds")
        self.assertEqual(lines[3], "Eq (equal): P1 - does not hold: moved")

    def test_no_relations_says_so(self):
        payload = {"artifacts": [{"kind": "feature_relations", "payload": {"relations": []}}]}
        self.assertIn("No feature relations", result_text.header_lines("List Relations", payload))


class SourceContracts(unittest.TestCase):
    def _read(self, *parts):
        with open(os.path.join(_ROOT, *parts), encoding="utf-8") as handle:
            return handle.read()

    def test_circular_pattern_name_default_is_blank(self):
        source = self._read("Gui", "commands.py")
        self.assertNotIn('OptionField("name", "Name", "text", "PolarPattern")', source)
        self.assertIsNotNone(re.search(r'OptionField\("name", "Name", "text", ""\),\s*\)\s*def params', source))

    def test_unsuppress_checks_state_first(self):
        source = self._read("Gui", "commands_history.py")
        self.assertIn("is not suppressed; nothing to restore", source)


class IsSuppressed(unittest.TestCase):
    def test_flag_or_hold(self):
        from test_param_gui import _STUBS  # noqa: PLC0415
        with _STUBS:
            from Gui import commands_history  # noqa: PLC0415
            from foamcad.cad import history  # noqa: PLC0415
            with mock.patch.object(history, "reasons", lambda obj: getattr(obj, "_r", [])):
                self.assertFalse(commands_history.is_suppressed(None))
                self.assertTrue(commands_history.is_suppressed(types.SimpleNamespace(Suppressed=True)))
                self.assertTrue(commands_history.is_suppressed(
                    types.SimpleNamespace(Suppressed=False, _r=[{"kind": history.SUPPRESS}])))
                self.assertFalse(commands_history.is_suppressed(types.SimpleNamespace(Suppressed=False, _r=[])))


if __name__ == "__main__":
    unittest.main()
