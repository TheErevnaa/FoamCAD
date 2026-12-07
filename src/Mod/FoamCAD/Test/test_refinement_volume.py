# SPDX-License-Identifier: LGPL-2.1-or-later
"""Refinement Volume per-side margins and flow extension: the pure parts.

The per-face clearance arithmetic (`foamcad.cfd.domain`), where each side's
in-canvas handle sits (`pick_anchor.cfd_handle`), the facade's declared keys
and the panel -> params mapping (`Gui.commands.refinement_params`). Runs
without FoamCAD; `refinement_volume_native_check.py` builds the box and
`refinement_volume_gui_check.py` drives the live panel and handles.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})


def _stub(name):
    module = sys.modules.get(name) or _STUBS.stubs.get(name)
    if module is None:
        module = types.ModuleType(name)
        _STUBS.stubs[name] = module  # BUG-2453: in sys.modules only while this module imports and runs
    return module


_stub("FoamApp").ActiveDocument = None
_stub("FoamGui")

with _STUBS:
    from foamcad.cad.pick_anchor import cfd_handle  # noqa: E402
    from foamcad.cfd.domain import (  # noqa: E402
        Bounds, DomainError, extended_padding, face_padding, flow_faces, padded_box, snap_axis,
    )
    from foamcad.facade.params import DECLARED  # noqa: E402
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

BOX = ((0.0, 0.0, 0.0), (10.0, 4.0, 2.0))


class DomainTests(unittest.TestCase):
    def test_flow_faces(self):
        self.assertEqual(flow_faces("+x"), ("-x", "+x"))
        self.assertEqual(flow_faces("-y"), ("+y", "-y"))
        self.assertEqual(flow_faces("z"), ("-z", "+z"))

    def test_face_padding_defaults_to_the_uniform_margin(self):
        faces = face_padding({"+x": 7.0}, default=2.0)
        self.assertEqual(faces, {"-x": 2.0, "+x": 7.0, "-y": 2.0, "+y": 2.0, "-z": 2.0, "+z": 2.0})

    def test_face_padding_refuses_unknown_and_negative(self):
        with self.assertRaises(DomainError):
            face_padding({"+w": 1.0})
        with self.assertRaises(DomainError):
            face_padding({"-z": -0.5})

    def test_extension_lands_on_the_flow_faces(self):
        faces = extended_padding(face_padding({}, 1.0), "-x", upstream=3.0, downstream=20.0)
        self.assertEqual(faces["+x"], 4.0)   # flow enters through +X
        self.assertEqual(faces["-x"], 21.0)  # and its wake leaves through -X
        self.assertEqual(faces["+y"], 1.0)
        box = padded_box(Bounds(0, 0, 0, 10, 4, 2), faces)
        self.assertEqual((box.xmin, box.xmax), (-21.0, 14.0))

    def test_extension_needs_a_flow_and_is_not_negative(self):
        with self.assertRaises(DomainError):
            extended_padding(face_padding({}), None, downstream=5.0)
        with self.assertRaises(DomainError):
            extended_padding(face_padding({}), "+x", upstream=-1.0)
        self.assertEqual(extended_padding(face_padding({}, 2.0)), face_padding({}, 2.0))

    def test_snap_axis(self):
        self.assertEqual(snap_axis((0, 0, -3)), ("-z", 0.0))
        axis, off = snap_axis((1.0, 0.2, 0.0))
        self.assertEqual(axis, "+x")
        self.assertAlmostEqual(off, 11.3099, places=3)
        with self.assertRaises(DomainError):
            snap_axis((0, 0, 0))


class HandleTests(unittest.TestCase):
    def test_each_side_handle_sits_on_its_own_face(self):
        cases = {
            "margin_xmin": ((0.0, 2.0, 1.0), (-1.0, 0.0, 0.0)),
            "margin_xmax": ((10.0, 2.0, 1.0), (1.0, 0.0, 0.0)),
            "margin_ymin": ((5.0, 0.0, 1.0), (0.0, -1.0, 0.0)),
            "margin_ymax": ((5.0, 4.0, 1.0), (0.0, 1.0, 0.0)),
            "margin_zmin": ((5.0, 2.0, 0.0), (0.0, 0.0, -1.0)),
            "margin_zmax": ((5.0, 2.0, 2.0), (0.0, 0.0, 1.0)),
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(cfd_handle("Refinement Volume", name, {}, BOX), expected)

    def test_extension_handles_start_beyond_the_flow_face_margin(self):
        values = {"flow_axis": "+x", "margin": 1.0, "uniform": True}
        self.assertEqual(cfd_handle("Refinement Volume", "extend_downstream", values, BOX),
                         ((11.0, 2.0, 1.0), (1.0, 0.0, 0.0)))
        self.assertEqual(cfd_handle("Refinement Volume", "extend_upstream", values, BOX),
                         ((-1.0, 2.0, 1.0), (-1.0, 0.0, 0.0)))
        per_side = {"flow_axis": "-z", "margin": 1.0, "uniform": False,
                    "margin_zmin": 5.0, "margin_zmax": 0.5}
        self.assertEqual(cfd_handle("Refinement Volume", "extend_downstream", per_side, BOX),
                         ((5.0, 2.0, -5.0), (0.0, 0.0, -1.0)))
        self.assertEqual(cfd_handle("Refinement Volume", "extend_upstream", per_side, BOX),
                         ((5.0, 2.0, 2.5), (0.0, 0.0, 1.0)))

    def test_no_extension_handle_without_a_flow(self):
        for flow in ("", "None", "Reference"):
            self.assertIsNone(cfd_handle("Refinement Volume", "extend_downstream",
                                         {"flow_axis": flow}, BOX))

    def test_uniform_margin_handle_unchanged(self):
        self.assertEqual(cfd_handle("Refinement Volume", "margin", {}, BOX),
                         ((5.0, 2.0, 2.0), (0.0, 0.0, 1.0)))
        self.assertIsNone(cfd_handle("Enclosure", "margin_xmin", {}, BOX))


class ParamsTests(unittest.TestCase):
    BASE = {
        "margin": 2.0, "uniform": True, "flow_axis": "None", "flow_ref": "", "reverse_flow": False,
        "extend_upstream": 0.0, "extend_downstream": 30.0, "level": 3, "name": "Refinement",
        **{name: 2.0 for name in commands.REFINEMENT_MARGIN_FIELDS},
    }

    def test_declared(self):
        declared = DECLARED["CFD.REFINEMENT_VOLUME"]
        for key in ("margin", "padding", "flow_axis", "flow_ref", "extend", "margins", "up_axis"):
            self.assertIn(key, declared)

    def test_uniform(self):
        self.assertEqual(commands.refinement_params(self.BASE),
                         {"level": 3, "margin": 2.0, "name": "Refinement"})

    def test_per_side(self):
        values = dict(self.BASE, uniform=False, margin_xmax=9.0, name="")
        params = commands.refinement_params(values)
        self.assertEqual(params["padding"], {"-x": 2.0, "+x": 9.0, "-y": 2.0, "+y": 2.0,
                                             "-z": 2.0, "+z": 2.0})
        self.assertNotIn("name", params)
        self.assertNotIn("extend", params)

    def test_flow_axis_and_reverse(self):
        params = commands.refinement_params(dict(self.BASE, flow_axis="+y", extend_upstream=1.0))
        self.assertEqual(params["flow_axis"], "+y")
        self.assertEqual(params["extend"], {"upstream": 1.0, "downstream": 30.0})
        params = commands.refinement_params(dict(self.BASE, flow_axis="+y", reverse_flow=True))
        self.assertEqual(params["flow_axis"], "-y")

    def test_flow_reference(self):
        params = commands.refinement_params(dict(self.BASE, flow_axis="Reference",
                                                 flow_ref=" Body.Face3 ", reverse_flow=True))
        self.assertEqual(params["flow_ref"], "-Body.Face3")
        self.assertNotIn("flow_axis", params)

    def test_every_face_has_one_field(self):
        self.assertEqual(sorted(commands.REFINEMENT_MARGIN_FIELDS.values()),
                         sorted(["-x", "+x", "-y", "+y", "-z", "+z"]))


if __name__ == "__main__":
    unittest.main()
