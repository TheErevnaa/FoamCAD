# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4035: a stand-alone (Part path) CAD.PAD / CAD.REVOLVE of a profile whose closed loops cross or touch is
built from a merged profile (the union of its regions), not from the profile's overlapping faces. Plain CPython
with stand-ins; the real kernel is in bug4035_pad_overlap_check.py."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs

from foamcad.cad import handlers, partdesign  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402
from _module_stubs import patch_modules  # noqa: E402

with patch_modules({"FoamApp": types.ModuleType("FoamApp")}):
    from foamcad.cad import sketch_surface  # noqa: E402


class Wire:
    """A circle at (x, 0) of radius `r`: distToShape is the gap between two rims (0 where they cross or touch)."""

    def __init__(self, x, r):
        self.x, self.r = x, r

    def isClosed(self):
        return True

    def distToShape(self, other):
        d, outer, inner = abs(self.x - other.x), max(self.r, other.r), min(self.r, other.r)
        gap = d - self.r - other.r if d > self.r + other.r else (outer - inner - d if d < outer - inner else 0.0)
        return gap, None, None


class Shape:
    def __init__(self, *wires, faces=()):
        self.Wires, self.Faces = list(wires), list(faces)

    def isNull(self):
        return False


class Profile:
    Name = "Sketch"

    def __init__(self, shape):
        self.Shape = shape


class Feature:
    def __init__(self, name):
        self.Name = name
        self.Shape = SimpleNamespace(Solids=[object()])


class Doc:
    def __init__(self, profile):
        self.profile = profile
        self.added = []

    def getObject(self, name):
        return self.profile if name == self.profile.Name else None

    def addObject(self, type_id, name):
        obj = Feature(name)
        self.added.append((type_id, obj))
        return obj


OVERLAP = Shape(Wire(0, 5), Wire(6, 5))
TOUCHING = Shape(Wire(0, 5), Wire(10, 5))
DISJOINT = Shape(Wire(0, 5), Wire(20, 5))
NESTED = Shape(Wire(0, 5), Wire(0, 2))


class LoopsOverlap(unittest.TestCase):
    def test_crossing_and_touching_loops_overlap(self):
        self.assertTrue(sketch_surface.loops_overlap(OVERLAP))
        self.assertTrue(sketch_surface.loops_overlap(TOUCHING))

    def test_disjoint_nested_single_and_faced_profiles_do_not(self):
        self.assertFalse(sketch_surface.loops_overlap(DISJOINT))
        self.assertFalse(sketch_surface.loops_overlap(NESTED))
        self.assertFalse(sketch_surface.loops_overlap(Shape(Wire(0, 5))))
        self.assertFalse(sketch_surface.loops_overlap(Shape(Wire(0, 5), Wire(6, 5), faces=[object()])))
        self.assertFalse(sketch_surface.loops_overlap(None))


class PartPathSource(unittest.TestCase):
    def run_op(self, handler, shape, command_id, **params):
        profile = Profile(shape)
        doc = Doc(profile)
        ctx = SimpleNamespace(command=SimpleNamespace(command_id=command_id, params={"profile": "Sketch", **params}),
                              document=doc, created=[], modified=[])
        merged = SimpleNamespace(Name="SketchMerged")
        with mock.patch.object(partdesign, "wanted", return_value=False), \
                mock.patch.object(partdesign, "body_by_default", return_value=False), \
                mock.patch.object(partdesign, "stand_alone_drops", return_value=False), \
                mock.patch.object(partdesign, "_custom_direction", return_value=None), \
                mock.patch.object(handlers, "revolve_crossing", return_value=None), \
                mock.patch.object(handlers, "revolve_direction", return_value=(0, 1, 0)), \
                mock.patch.object(handlers, "_foamcad", return_value=SimpleNamespace(Vector=lambda *a: a)), \
                mock.patch.object(handlers, "_recompute"), mock.patch.object(handlers, "_record"), \
                mock.patch.object(handlers, "_hide_consumed"), \
                patch_modules({"foamcad.cad.sketch_surface": sketch_surface}), \
                mock.patch.object(sketch_surface, "merged_profile", return_value=merged) as made:
            handler(ctx)
        feature = doc.added[-1][1]
        return getattr(feature, "Base", None) or getattr(feature, "Source", None), profile, merged, made, ctx

    def test_pad_of_overlapping_loops_extrudes_the_merged_profile(self):
        source, profile, merged, made, ctx = self.run_op(handlers.pad, OVERLAP, "CAD.PAD", length=Quantity(4, "mm"),
                                                         body=False)
        self.assertIs(source, merged)
        made.assert_called_once()
        self.assertIs(made.call_args.args[1], profile)
        self.assertIn("SketchMerged", [ref.identifier for ref in ctx.created])

    def test_revolve_of_overlapping_loops_turns_the_merged_profile(self):
        source, _profile, merged, made, _ctx = self.run_op(handlers.revolve, OVERLAP, "CAD.REVOLVE", axis="Y",
                                                           angle=Quantity(90, "deg"))
        self.assertIs(source, merged)
        made.assert_called_once()

    def test_disjoint_and_nested_loops_keep_the_profile(self):
        for shape in (DISJOINT, NESTED):
            for handler, command_id, params in ((handlers.pad, "CAD.PAD", {"length": Quantity(4, "mm")}),
                                                (handlers.revolve, "CAD.REVOLVE", {"axis": "Y"})):
                with self.subTest(command_id=command_id, shape=shape):
                    source, profile, _merged, made, _ctx = self.run_op(handler, shape, command_id, **params)
                    self.assertIs(source, profile)
                    made.assert_not_called()


if __name__ == "__main__":
    unittest.main()
