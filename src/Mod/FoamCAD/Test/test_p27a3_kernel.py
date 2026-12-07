# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane A3: kernel robustness rows on real geometry, pinned on plain doubles."""
import inspect
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from _module_stubs import patch_modules
from foamcad.cad import crossing, handlers


class _Placement:
    """A translation-only Placement stand-in: enough to tell the Body's frame from a feature's."""

    def __init__(self, x=0.0):
        self.x = x

    def inverse(self):
        return _Placement(-self.x)

    def multiply(self, other):
        return _Placement(self.x + other.x)


class _Shape:
    def __init__(self, x):
        self.Placement = _Placement(x)

    def copy(self):
        return _Shape(self.Placement.x)


class _Body:
    def __init__(self, x):
        self.Placement = _Placement(x)


class TestDraftInTheBodyFrame(unittest.TestCase):
    """BUG-3930: a Draft on K03_r90 / K03_tilt (PartDesign Body, Pad placed at its sketch) grew the volume."""

    def test_the_body_shape_loses_the_body_placement_only(self):
        body = _Body(335.0)
        body_shape = _Shape(335.0 + 200.0)  # Body Placement on top of the Pad's own
        self.assertEqual(handlers._body_local(body_shape, body).Placement.x, 200.0)
        self.assertEqual(handlers._body_local(_Shape(200.0)).Placement.x, 200.0)  # the tip: already Body-local
        self.assertEqual(body_shape.Placement.x, 535.0)  # a copy is changed, not the shape

    def test_the_draft_takes_the_base_placement_before_its_first_recompute(self):
        source = inspect.getsource(handlers.draft)
        placed = source.index("obj.Placement = current.Placement")
        self.assertLess(placed, source.index("_recompute(ctx, obj)", placed))
        self.assertNotIn("Placement = _foamcad().Placement()", source)  # no frame reset to the feature's own

class _Vec:
    def __init__(self, x):
        self.x = x

    def __sub__(self, other):
        return _Vec(self.x - other.x)

    @property
    def Length(self):  # noqa: N802 - FreeCAD API
        return abs(self.x)


class _Edge:
    def __init__(self, key):
        self.key = key

    def isSame(self, other):  # noqa: N802 - FreeCAD API
        return self.key == other.key


class _Face:
    def __init__(self, area, centre, edges=()):
        self.Area, self.CenterOfMass, self.Edges = area, _Vec(centre), [_Edge(e) for e in edges]

    def isSame(self, other):  # noqa: N802 - FreeCAD API
        return self is other


class _Solid:
    """A shape double: faces for the fingerprint, and a BOP check that records every run."""

    def __init__(self, faces, volume=1.0, crossing=False, checked=None):
        self.Faces, self.Volume, self.crossing, self.checked = faces, volume, crossing, checked
        self.Area, self.Solids = sum(f.Area for f in faces), [object()]

    def check(self, bop=False):
        if self.checked is not None:
            self.checked.append(self)
        if self.crossing and bop:
            raise ValueError("Shape is invalid: BOPAlgo_SelfIntersect")


class _Feature:
    """A document object double that takes dynamic properties, like App::DocumentObject."""

    def __init__(self, name, shape, *inputs):
        self.Name = self.Label = name
        self.Shape, self.OutList, self.status = shape, list(inputs), {}

    def addProperty(self, kind, name, group, doc):  # noqa: N802 - FreeCAD API
        setattr(self, name, "")

    def setPropertyStatus(self, name, status):  # noqa: N802 - FreeCAD API
        self.status[name] = status


class TestCrossingVerdicts(unittest.TestCase):
    """D22 (BUG-3666 / BUG-3983) part 1: an edit checks the faces it touched; verdicts are kept in the document."""

    def test_the_verdict_is_kept_on_the_object_and_goes_stale_with_its_shape(self):
        pad = _Feature("Pad", _Solid([_Face(10.0, 0.0), _Face(20.0, 5.0)]))
        self.assertIsNone(crossing.stored(pad))
        crossing.store(pad, crossing.CLEAN)
        self.assertEqual(crossing.stored(pad), crossing.CLEAN)
        self.assertEqual(pad.status[crossing.PROPERTY], ["Hidden", "Output"])  # saved, not in the panel, no touch
        pad.Shape = _Solid([_Face(10.0, 0.0), _Face(21.0, 5.0)])  # a recompute changed it
        self.assertIsNone(crossing.stored(pad))

    def test_only_the_faces_the_edit_made_are_touched(self):
        before = _Solid([_Face(10.0, 0.0), _Face(20.0, 5.0), _Face(30.0, 9.0)])
        after = _Solid([_Face(10.0, 0.0), _Face(4.0, 2.0), _Face(30.0, 9.0), _Face(3.0, 7.0)])
        self.assertEqual(crossing.touched(before, after), [2, 4])

    def test_the_local_check_runs_on_the_touched_faces_and_their_neighbours_only(self):
        a, b, c, d = _Face(1, 0, "pq"), _Face(2, 1, "qr"), _Face(3, 2, "st"), _Face(4, 3, "rs")
        shape = _Solid([a, b, c, d])
        self.assertEqual(crossing.region(shape, [2]), [b, a, d])
        seen = []
        with patch_modules({"Part": SimpleNamespace(Compound=list)}):
            self.assertTrue(crossing.local_crossing(shape, [2], lambda part: seen.append(part) or True))
        self.assertEqual(seen, [[b, a, d]])
        self.assertFalse(crossing.local_crossing(shape, [], lambda part: self.fail("nothing touched, no check")))

    def test_an_edit_reads_stored_verdicts_and_runs_no_whole_body_pass(self):
        checked = []
        fusion = _Feature("Fusion", _Solid([_Face(5, 0)], checked=checked))
        fillet = _Feature("Fillet", _Solid([_Face(6, 0)], crossing=True, checked=checked), fusion)
        shell = _Feature("Shell", _Solid([_Face(7, 0)], crossing=True, checked=checked), fillet)
        self.assertIsNone(handlers.crossing_step(shell))  # nothing stored: no claim and no 40 s pass
        crossing.store(fusion, crossing.CLEAN)
        crossing.store(fillet, crossing.CROSSING)
        crossing.store(shell, crossing.CROSSING)
        self.assertIn("starts at the step Fillet:", handlers.crossing_step(shell))
        self.assertEqual(checked, [])

    def test_a_blend_checks_its_touched_faces_not_the_whole_body(self):
        source = inspect.getsource(handlers._blend)
        self.assertIn("crossing.local_crossing(obj.Shape, crossing.touched(base.Shape, obj.Shape)", source)
        self.assertNotIn("_self_intersecting(obj.Shape)", source)
        self.assertIn("crossing.store(obj, crossing.CLEAN)", source)


class TestCheckGeometry(unittest.TestCase):
    """D22 part 2: the whole-body pass is the Check Geometry command, a background facade job with a ribbon entry."""

    def _run(self, target):
        ctx = SimpleNamespace(command=SimpleNamespace(params={"target": target.Name}), artifacts=[])
        with mock.patch.object(handlers, "_object", lambda _ctx, name: target), \
                mock.patch.object(handlers, "_record") as record:
            crossing.check_geometry(ctx)
        record.assert_called_once_with(ctx, target, created=False)
        return ctx.artifacts[0].payload

    def test_the_whole_history_is_checked_and_every_verdict_kept(self):
        fusion = _Feature("Fusion", _Solid([_Face(5, 0)]))
        fillet = _Feature("Fillet", _Solid([_Face(6, 0)], crossing=True), fusion)
        shell = _Feature("Shell", _Solid([_Face(7, 0)], crossing=True), fillet)
        report = self._run(shell)
        self.assertTrue(report["crossing"])
        self.assertIn("starts at the step Fillet:", report["summary"])
        self.assertEqual([crossing.stored(o) for o in (shell, fillet, fusion)],
                         [crossing.CROSSING, crossing.CROSSING, crossing.CLEAN])

    def test_a_clean_body_says_so(self):
        report = self._run(_Feature("Pad", _Solid([_Face(5, 0)])))
        self.assertFalse(report["crossing"])
        self.assertIn("no faces cross", report["summary"])

    def test_it_is_a_registered_op_with_a_stock_icon_ribbon_entry(self):
        from foamcad.cad import features  # noqa: PLC0415
        from foamcad.facade.param_spec import SPEC  # noqa: PLC0415

        self.assertIs(features.FEATURE_HANDLERS["CAD.CHECK.GEOMETRY"], crossing.check_geometry)
        self.assertTrue(SPEC["CAD.CHECK.GEOMETRY"]["target"].required)
        gui = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Gui")
        with open(os.path.join(gui, "ribbon_spec.py"), encoding="utf-8") as fh:
            spec = fh.read()
        self.assertIn('B("Check Self-Intersection", "FoamCAD_CheckGeometry", "overlap", facade="CAD.CHECK.GEOMETRY")', spec)
        self.assertGreater(spec.count('"overlap"'), 1)  # stock Part_XOR, as Detect Overlap uses
        with open(os.path.join(gui, "commands_datum_analysis.py"), encoding="utf-8") as fh:
            command = fh.read()
        self.assertIn('"FoamCAD_CheckGeometry": CheckGeometry', command)
        # through invoke with a `then`: a scheduler worker job, so the job bar shows it and Cancel stops it
        self.assertIn("invoke(self.operation_id, then=done, target=picks[0][0])", command)


class TestSketchOnAPlacedBodyFace(unittest.TestCase):
    """BUG-3959: New Sketch on the tilted K03's top face attached to the Pad's Body-local face (a horizontal plane
    through the body) and the imprint swapped the body for an unplaced copy; it attaches to the Body now.

    PLAN-027 INT2: lane C's BUG-3943 already maps the tip to its Body (linked_edit.body_of_tip) and leaves an
    in-context sketch (context_host) on the tip; NS9's second mapping at the attachment overrode that exclusion.
    One mapping remains, C's."""

    def test_the_tip_of_a_body_attaches_through_the_body(self):
        from foamcad.cad.linked_edit import body_of_tip

        body = SimpleNamespace(TypeId="PartDesign::Body", Tip=None)
        tip = SimpleNamespace(TypeId="PartDesign::Pad", getParentGeoFeatureGroup=lambda: body)
        earlier = SimpleNamespace(TypeId="PartDesign::Pad", getParentGeoFeatureGroup=lambda: body)
        body.Tip = tip
        part = SimpleNamespace(TypeId="Part::Box", getParentGeoFeatureGroup=lambda: None)
        in_part = SimpleNamespace(TypeId="PartDesign::Pad",
                                  getParentGeoFeatureGroup=lambda: SimpleNamespace(TypeId="App::Part"))
        self.assertIs(body_of_tip(tip), body)
        self.assertIsNone(body_of_tip(earlier))
        self.assertIsNone(body_of_tip(part))
        self.assertIsNone(body_of_tip(in_part))

    def test_one_mapping_and_context_host_keeps_the_tip(self):
        source = inspect.getsource(handlers.create_sketch)
        self.assertEqual(source.count("body_of_tip(base_object) or base_object"), 1)
        self.assertIn('if face_index is not None and not params.get("context_host"):', source)
        self.assertIn('obj.AttachmentSupport = [(base_object, (f"Face{face_index}",))]', source)
        self.assertFalse(hasattr(handlers, "_tip_body"))


if __name__ == "__main__":
    unittest.main()
