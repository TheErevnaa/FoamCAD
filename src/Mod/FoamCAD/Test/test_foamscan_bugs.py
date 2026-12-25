# SPDX-License-Identifier: LGPL-2.1-or-later
"""Regression tests for the FoamScan-reported defects (BUG-2273..2293)."""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import discover  # noqa: E402
from foamcad.agent.codec import decode  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.capability import CapabilityRegistry, default_policy  # noqa: E402


class TestCodecAndDiscovery(unittest.TestCase):
    def test_output_reference_null_index_is_absent(self):  # BUG-2283
        ref = decode({"$type": "output", "step": "a", "index": None})
        self.assertEqual((ref.step, ref.index), ("a", 0))

    def test_output_reference_bad_index_still_refused(self):
        for bad in (1.5, "0", True):
            with self.assertRaises(ValueError):
                decode({"$type": "output", "step": "a", "index": bad})

    def test_output_reference_negative_index_counts_from_the_end(self):  # BUG-4215
        self.assertEqual(decode({"$type": "output", "step": "a", "index": -1}).index, -1)

    def test_unknown_capability_family_is_refused(self):  # BUG-2282
        registry = CapabilityRegistry.from_csv()
        with self.assertRaises(CadApiError) as ctx:
            discover(registry, default_policy(), family="cad")
        self.assertIn("cad_modelling", str(ctx.exception))
        self.assertTrue(discover(registry, default_policy(), family="cad_modelling"))


class TestStartPageAndLauncher(unittest.TestCase):
    def test_start_page_attribution_names_the_upstream(self):  # BUG-2273
        text = (Path(__file__).resolve().parents[1] / "Gui" / "startpage.py").read_text(encoding="utf-8")
        self.assertIn("modified distribution based on FreeCAD.", text)
        self.assertNotIn("modified distribution based on FoamCAD", text)

    def test_mcp_json_points_at_the_foamcad_checkout(self):  # BUG-2287
        root = Path(__file__).resolve().parents[5] / ".mcp.json"
        if not root.exists():
            self.skipTest(".mcp.json is outside this checkout")
        text = root.read_text(encoding="utf-8")
        self.assertIn("foamcad-src", text)
        self.assertNotIn("freecad-src", text)


class _Vec:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z

    @property
    def Length(self):
        return (self.x ** 2 + self.y ** 2 + self.z ** 2) ** 0.5

    def normalize(self):
        n = self.Length
        self.x, self.y, self.z = self.x / n, self.y / n, self.z / n

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    def __mul__(self, k):
        return _Vec(self.x * k, self.y * k, self.z * k)


class _Obj:
    TypeId = "Part::Extrusion"
    Name = "Pad"

    def __init__(self):
        self.Reversed = False
        self.Shape = type("S", (), {"Solids": [1]})()


class _Doc:
    def __init__(self):
        self.made = []

    def addObject(self, type_id, name):
        obj = _Obj()
        self.made.append(obj)
        return obj


class TestPadDirection(unittest.TestCase):
    """BUG-2289: CAD.PAD direction/reversed reach the stand-alone Part extrusion (body=False since BUG-3023)."""

    def _pad(self, **params):
        import types  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415

        from foamcad.cad import handlers, partdesign, solid_edit  # noqa: PLC0415
        from foamcad.facade.envelope import Quantity  # noqa: PLC0415

        fake_app = types.ModuleType("FoamApp")
        fake_app.Vector = _Vec
        doc = _Doc()
        frame = types.SimpleNamespace(Rotation=types.SimpleNamespace(
            inverted=lambda: types.SimpleNamespace(multVec=lambda v: v)))
        profile = types.SimpleNamespace(Name="Sketch", Visibility=True, getGlobalPlacement=lambda: frame)
        command = types.SimpleNamespace(command_id="CAD.PAD", params={"profile": "Sketch", "body": False,  # BUG-3023
                                                                      "length": Quantity(10.0, "mm"), **params})
        ctx = types.SimpleNamespace(command=command, modified=[], created=[], warnings=[])
        with patch_modules({"FoamApp": fake_app}),                 mock.patch.object(handlers, "_doc", return_value=doc),                 mock.patch.object(handlers, "_object", return_value=profile),                 mock.patch.object(handlers, "_recompute"), mock.patch.object(handlers, "_record"),                 mock.patch.object(partdesign, "_doc", return_value=doc),                 mock.patch.object(partdesign, "_body_of", return_value=None),                 mock.patch.object(solid_edit, "travel", return_value=(None, _Vec(0, -1, 0))):
            handlers.pad(ctx)
        return doc.made

    def test_direction_makes_a_custom_dir_part_extrusion_not_a_body(self):
        made = self._pad(direction=[0, 1, 0])
        self.assertEqual(len(made), 1)
        self.assertEqual(made[0].DirMode, "Custom")
        self.assertEqual((made[0].Dir.x, made[0].Dir.y, made[0].Dir.z), (0.0, 1.0, 0.0))

    def test_reversed_turns_the_extrusion_round(self):
        made = self._pad(reversed=True)
        self.assertTrue(made[0].Reversed)
        self.assertEqual(made[0].DirMode, "Normal")

    def test_default_is_unchanged(self):
        made = self._pad()
        self.assertFalse(made[0].Reversed)
        self.assertEqual(made[0].DirMode, "Normal")


class TestSketchFrameReport(unittest.TestCase):
    def test_yz_sketch_reports_local_x_as_world_z(self):  # BUG-2291
        import types  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415

        from foamcad.cad import handlers  # noqa: PLC0415

        class V:
            def __init__(self, x, y, z):
                self.x, self.y, self.z = x, y, z

        class Rot:  # YZ plane: x -> Z, y -> Y, z -> -X
            def multVec(self, v):
                return V(-v.z, v.y, v.x)

        fake_app = types.ModuleType("FoamApp")
        fake_app.Vector = V
        sketch = types.SimpleNamespace(Name="Sketch", Placement=types.SimpleNamespace(
            Rotation=Rot(), Base=V(0, 0, 0)))
        ctx = types.SimpleNamespace(artifacts=[])
        with patch_modules({"FoamApp": fake_app}):
            handlers._report_sketch_frame(ctx, sketch)
        payload = ctx.artifacts[0].payload
        self.assertEqual((ctx.artifacts[0].kind, payload["local_x"], payload["local_y"], payload["normal"]),
                         ("sketch_frame", [0.0, 0.0, 1.0], [0.0, 1.0, 0.0], [-1.0, 0.0, 0.0]))


if __name__ == "__main__":
    unittest.main()
