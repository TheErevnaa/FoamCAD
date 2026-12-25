# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 E1-D: BUG-4702 weld leader knee and tile choice, BUG-4703 / BUG-4704 repaint of merged symbols and
hatches, BUG-4707 extents of a Part datum plane.  Plain CPython; the native part needs FoamCADCmd."""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()

from foamcad.cad import datum_ops  # noqa: E402
from foamcad.drawing import dims_ext as DX  # noqa: E402
from foamcad.drawing import model_ext as X  # noqa: E402


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, _MODULE / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


READY = _load("drawing_ready_p34_e1d", "Gui/drawing_ready.py")


class WeldLeader(unittest.TestCase):
    """BUG-4702."""

    def test_plain_leader_ends_at_the_clicked_place(self):
        # sheet y is up, TechDraw way points are y down
        self.assertEqual(DX.leader_points((10.0, 20.0), (40.0, 36.0)), [(0.0, 0.0), (30.0, -16.0)])

    def test_reference_line_runs_level_away_from_the_tip(self):
        self.assertEqual(DX.leader_points((10.0, 20.0), (40.0, 36.0), 24.0), [(0.0, 0.0), (30.0, -16.0), (54.0, -16.0)])
        self.assertEqual(DX.leader_points((10.0, 20.0), (-20.0, 4.0), 24.0), [(0.0, 0.0), (-30.0, 16.0), (-54.0, 16.0)])

    def test_tile_row_and_drawing_of_each_side(self):
        # TechDraw draws row 0 above the reference line (the "Up" drawings stand on it), row -1 below
        self.assertEqual((X.WELD_ROWS["arrow"], X.weld_symbol_file("fillet", "arrow")), (0, "filletUp.svg"))
        self.assertEqual((X.WELD_ROWS["other"], X.weld_symbol_file("v_groove", "other")), (-1, "VDown.svg"))
        self.assertEqual(X.weld_symbol_file("plug", "arrow"), "plug.svg")


class FakeObj:
    def __init__(self, name, type_id):
        self.Name, self.TypeId, self.touched = name, type_id, 0

    def touch(self):
        self.touched += 1


class FakeDoc:
    def __init__(self, objs):
        self.objs = {o.Name: o for o in objs}
        self.Objects = list(objs)
        self.recomputed = []

    def getObject(self, name):
        return self.objs.get(name)

    def recompute(self, objs):
        self.recomputed.append([o.Name for o in objs])


def _ref(name, kind="object"):
    return SimpleNamespace(kind=kind, identifier=name)


class Repaint(unittest.TestCase):
    """BUG-4703 / BUG-4704: what a worker's result leaves undrawn is repainted on the master."""

    def setUp(self):
        self.sym = FakeObj("Finish", "TechDraw::DrawViewSymbol")
        self.hatch = FakeObj("Hatch", "TechDraw::DrawGeomHatch")
        self.shows = SimpleNamespace(FaceTransparency=0)
        self.hatch.Source = (SimpleNamespace(ViewObject=self.shows), ["Face0"])  # only a hatch has one
        self.weld = FakeObj("Weld", "TechDraw::DrawWeldSymbol")
        self.dim = FakeObj("Dim", "TechDraw::DrawViewDimension")
        self.doc = FakeDoc([self.sym, self.hatch, self.weld, self.dim])
        self.queue = []

    def schedule(self, _ms, fn):
        self.queue.append(fn)

    def test_symbols_hatches_and_welds_are_touched_and_recomputed_once(self):
        result = SimpleNamespace(created=[_ref("Finish"), _ref("Dim"), _ref("Weld"), _ref("Gone")],
                                 modified=[_ref("Hatch"), _ref("Finish"), _ref("Finish", "region")])
        names = READY.repaint(self.doc, result, schedule=self.schedule)
        self.assertEqual(names, ["Finish", "Weld", "Hatch"])
        self.assertEqual(self.doc.recomputed, [], "nothing runs inside the apply call")
        self.queue.pop(0)()
        self.assertEqual(self.doc.recomputed, [["Finish", "Weld", "Hatch"]])
        self.assertEqual((self.sym.touched, self.hatch.touched, self.weld.touched, self.dim.touched), (1, 1, 1, 0))
        self.assertEqual(self.shows.FaceTransparency, 100, "the view lets the hatch show (BUG-4897)")

    def test_a_note_is_repainted_with_its_leader(self):  # BUG-4848: the result names the note only
        note, leader = FakeObj("Note", "TechDraw::DrawRichAnno"), FakeObj("NoteLeader", "TechDraw::DrawLeaderLine")
        note.FcLeader = "NoteLeader"
        doc = FakeDoc([note, leader])
        READY.repaint(doc, SimpleNamespace(created=[], modified=[_ref("Note")]), schedule=self.schedule)
        self.queue.pop(0)()
        self.assertEqual(doc.recomputed, [["Note", "NoteLeader"]])

    def test_nothing_to_repaint_schedules_nothing(self):
        READY.repaint(self.doc, SimpleNamespace(created=[_ref("Dim")], modified=[]), schedule=self.schedule)
        self.assertEqual(self.queue, [])

    def test_object_deleted_before_the_tick_is_skipped(self):
        READY.repaint(self.doc, SimpleNamespace(created=[_ref("Finish"), _ref("Hatch")], modified=[]),
                      schedule=self.schedule)
        del self.doc.objs["Finish"]
        self.queue.pop(0)()
        self.assertEqual(self.doc.recomputed, [["Hatch"]])

    def test_the_post_apply_hook_repaints(self):
        READY.after_apply(SimpleNamespace(_document=self.doc), None,
                          SimpleNamespace(created=[_ref("Finish")], modified=[]), schedule=self.schedule)
        self.assertEqual(len(self.queue), 1)
        self.queue.pop(0)()
        self.assertEqual(self.doc.recomputed, [["Finish"]])


class PlaneExtents(unittest.TestCase):
    """BUG-4707."""

    def test_fitted_to_the_face_with_a_border(self):
        # a 20 x 30 face whose corner, not centre, is the plane's origin
        face = [(0.0, 0.0), (20.0, 0.0), (20.0, 30.0), (0.0, 30.0)]
        self.assertEqual(datum_ops.plane_extents(face), [10.0, 15.0, 13.0, 18.0])

    def test_display_size_is_a_square_centred_on_the_face(self):
        face = [(0.0, 0.0), (20.0, 0.0), (20.0, 30.0), (0.0, 30.0)]
        self.assertEqual(datum_ops.plane_extents(face, 80.0), [10.0, 15.0, 40.0, 40.0])

    def test_without_geometry_it_is_about_the_origin(self):
        self.assertEqual(datum_ops.plane_extents([]), [0.0, 0.0, 50.0, 50.0])
        self.assertEqual(datum_ops.plane_extents([], 30.0), [0.0, 0.0, 15.0, 15.0])
        self.assertEqual(datum_ops.plane_extents([(5.0, 7.0)]), [5.0, 7.0, 50.0, 50.0])


@unittest.skipIf(FoamApp is None, native_reason())
class NativePlaneDisplay(unittest.TestCase):
    def setUp(self):
        from foamcad.cad.handlers import register_all
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Facade
        from foamcad.revision import RevisionGraph
        from foamcad.semantic import RegionTable

        self.doc = FoamApp.newDocument("P34E1D")
        self.doc_name = self.doc.Name
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)
        box = self.doc.addObject("Part::Box", "Box")  # x 0..10, y 0..20, z 0..30; Face6 is the top, z = 30
        box.Length, box.Width, box.Height = 10, 20, 30
        self.doc.recompute()

    def tearDown(self):
        FoamApp.closeDocument(self.doc_name)

    def run_op(self, op, **params):
        from foamcad.facade import Actor, Command, Source

        result = self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))
        self.assertTrue(result.succeeded, result.message)
        return [self.doc.getObject(ref.identifier) for ref in result.created]

    def world_rect(self, plane):
        cx, cy, hx, hy = plane.DisplayExtents
        corners = [plane.Placement.multVec(FoamApp.Vector(cx + sx * hx, cy + sy * hy, 0))
                   for sx in (-1, 1) for sy in (-1, 1)]
        return ([round(min(getattr(c, k) for c in corners), 6) for k in "xyz"],
                [round(max(getattr(c, k) for c in corners), 6) for k in "xyz"])

    def test_plane_on_a_face_with_a_display_size_is_that_square_over_the_face(self):
        from foamcad.facade import Quantity

        plane = self.run_op("CAD.DATUM.CREATE", kind="plane", reference="Box.Face6", size=Quantity(40.0, "mm"))[0]
        self.assertEqual(plane.TypeId, "Part::DatumPlane")
        self.assertEqual(self.world_rect(plane), ([-15.0, -10.0, 30.0], [25.0, 30.0, 30.0]))
        self.assertNotIn("Touched", plane.State)

    def test_plane_on_a_face_without_a_size_covers_the_face(self):
        plane = self.run_op("CAD.DATUM.CREATE", kind="plane", reference="Box.Face6")[0]
        self.assertEqual(self.world_rect(plane), ([-2.0, -2.0, 30.0], [12.0, 22.0, 30.0]))

    def test_world_plane_is_the_display_size_about_its_position(self):
        from foamcad.facade import Quantity

        plane = self.run_op("CAD.DATUM.CREATE", kind="plane", plane="XY", size=Quantity(60.0, "mm"),
                            position=[Quantity(v, "mm") for v in (5.0, 5.0, 5.0)])[0]
        self.assertEqual(self.world_rect(plane), ([-25.0, -25.0, 5.0], [35.0, 35.0, 5.0]))

    def test_bounding_box_planes_cover_the_box_faces(self):
        made = {o.Name: o for o in self.run_op("CAD.DATUM.BBOX", targets=["Box"], planes="faces", points="none")
                if o.TypeId == "Part::DatumPlane"}
        self.assertEqual(self.world_rect(made["BBoxZMax"]), ([-2.0, -2.0, 30.0], [12.0, 22.0, 30.0]))
        self.assertEqual(self.world_rect(made["BBoxXMin"]), ([0.0, -3.0, -3.0], [0.0, 23.0, 33.0]))


if __name__ == "__main__":
    unittest.main()
