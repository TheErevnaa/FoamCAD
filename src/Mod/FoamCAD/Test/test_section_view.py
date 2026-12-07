# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A4-06 / A2-25 / BUG-1251: the Section view's plane, read from a picked face, a picked plane or the
in-canvas dragger (plain CPython; `foamcad/cad/section_cap.py`'s pure half).

`plane_of` keeps any planar face's own normal; `plane_from_coin` turns what the dragger left in the clip node
back into the panel's Normal and Offset, with Flip keeping the plane where it is. A picked plane gives point +
normal, Offset and Flip act along it, and an oblique Cut here sends DIRECT.SECTION_EDIT's point + normal.
`manip_centre` starts the clip manipulator on the panel's plane (BUG-1251).
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.section_cap import (AXES, manip_centre, oblique_cut, panel_from_view, plane_from_coin,  # noqa: E402
                                     plane_misses, plane_of, reference_offset, reference_plane, section_reference,
                                     view_from_panel)

S = math.sqrt(0.5)


class TestPlaneOf(unittest.TestCase):
    def test_an_axis_face_reads_as_that_axis(self):
        self.assertEqual(plane_of((0, 0, 1), (3, 4, 12)), (2, AXES[2], 12))

    def test_the_top_face_of_a_box_seeds_z_at_its_height(self):
        # BUG-1251: a face at z = 20 seeds Normal Z, Offset 20.
        self.assertEqual(plane_of((0, 0, 1), (10, 10, 20)), (2, AXES[2], 20))

    def test_a_reversed_axis_face_reads_as_plus_axis(self):
        self.assertEqual(plane_of((0, 0, -1), (0, 0, 5)), (2, AXES[2], 5))

    def test_a_tilted_face_keeps_its_normal(self):
        index, normal, offset = plane_of((1, 0, 1), (10, 0, 0))
        self.assertIsNone(index)
        for got, want in zip(normal, (S, 0, S)):
            self.assertAlmostEqual(got, want)
        self.assertAlmostEqual(offset, 10 * S)


class TestViewSectionOnThePanel(unittest.TestCase):
    """BUG-2781: view_section's plane (normal to the hidden side) on the Section View panel and back."""

    def test_a_minus_x_normal_keeps_x_above_as_panel_x(self):
        self.assertEqual(panel_from_view((0, 0, 0), (-1, 0, 0)), (0, AXES[0], 0.0, False))

    def test_hiding_x_above_20_is_x_flipped_at_20(self):
        self.assertEqual(panel_from_view((20, 0, 0), (1, 0, 0)), (0, AXES[0], 20.0, True))

    def test_a_z_plane_at_10(self):
        self.assertEqual(panel_from_view((0, 0, 10), (0, 0, -1)), (2, AXES[2], 10.0, False))

    def test_an_oblique_plane_is_custom(self):
        index, normal, offset, flip = panel_from_view((10, 0, 0), (-1, 0, -1))
        self.assertIsNone(index)
        self.assertFalse(flip)
        for got, want in zip(normal, (S, 0, S)):
            self.assertAlmostEqual(got, want)
        self.assertAlmostEqual(offset, 10 * S)

    def test_the_round_trip_keeps_the_plane_and_the_hidden_side(self):
        for point, normal in (((20, 0, 0), (1, 0, 0)), ((0, 5, 0), (0, -1, 0)), ((3, 0, 4), (1, 0, 1))):
            with self.subTest(normal=normal):
                index, axis, offset, flip = panel_from_view(point, normal)
                clip = tuple(-c for c in axis) if flip else axis  # _section_plane: Flip reverses both
                back_point, back_normal = view_from_panel(clip, -offset if flip else offset)
                unit = tuple(c / math.sqrt(sum(v * v for v in normal)) for c in normal)
                for got, want in zip(back_normal, unit):
                    self.assertAlmostEqual(got, want)
                self.assertAlmostEqual(sum((p - q) * n for p, q, n in zip(back_point, point, unit)), 0.0)


class TestFromDragger(unittest.TestCase):
    def test_a_translated_axis_plane_reads_its_new_offset(self):
        self.assertEqual(plane_from_coin((0, 1, 0), 7.5), (1, AXES[1], 7.5, False))

    def test_a_reversed_axis_clip_reads_as_flip(self):
        self.assertEqual(plane_from_coin((0, 0, -1), -12.0), (2, AXES[2], 12.0, True))

    def test_a_rotated_plane_reads_as_face_normal(self):
        index, normal, offset, flip = plane_from_coin((S, S, 0), 4.0)
        self.assertIsNone(index)
        self.assertFalse(flip)
        self.assertAlmostEqual(offset, 4.0)
        self.assertAlmostEqual(normal[0], S)

    def test_a_tilted_plane_keeps_the_panel_flip(self):
        index, normal, offset, flip = plane_from_coin((-S, -S, 0), -4.0, flipped=True)
        self.assertIsNone(index)
        self.assertTrue(flip)
        self.assertAlmostEqual(offset, 4.0)
        self.assertAlmostEqual(normal[0], S)

    def test_a_single_precision_axis_normal_still_reads_as_the_axis(self):
        self.assertEqual(plane_from_coin((0, 0, -0.9999999), 5.0)[::3], (2, True))

    def test_the_panel_keeps_the_side_the_dragger_left(self):
        """BUG-3207: whatever the dragger left in the clip (either sign along an axis), the panel's own plane
        read back from it (`_section_plane`: axis, offset, Flip reverses both) is that clip, so the next
        Apply keeps the same half."""
        clips = [(axis, d) for axis in AXES for d in (-7.5, 0.0, 12.0)]
        clips += [(tuple(-c for c in axis), d) for axis in AXES for d in (-7.5, 0.0, 12.0)]
        clips += [((S, S, 0.0), 4.0), ((-S, 0.0, -S), -3.0)]
        for normal, distance in clips:
            with self.subTest(normal=normal, distance=distance):
                index, panel_normal, offset, flip = plane_from_coin(normal, distance)
                axis = AXES[index] if index is not None else panel_normal
                kept = (tuple(-c for c in axis), -offset) if flip else (tuple(axis), offset)
                for got, want in zip(tuple(kept[0]) + (kept[1],), tuple(normal) + (distance,)):
                    self.assertAlmostEqual(got, want)


def _face(surface, normal, centre):
    vec = lambda c: SimpleNamespace(x=c[0], y=c[1], z=c[2])  # noqa: E731
    return SimpleNamespace(Surface=type(surface, (), {})(), ParameterRange=(0, 1, 0, 1),
                           normalAt=lambda u, v: vec(normal), CenterOfMass=vec(centre))


class TestPickedPlane(unittest.TestCase):
    def test_offset_moves_along_the_picked_normal(self):
        normal, distance = reference_plane((1, 0, 1), (10, 0, 0), offset=2.0)
        self.assertAlmostEqual(distance, 10 * S + 2.0)
        self.assertAlmostEqual(normal[2], S)

    def test_flip_keeps_the_picked_plane(self):
        plain = reference_plane((0, 1, 0), (0, 5, 0), offset=1.0)
        flipped = reference_plane((0, 1, 0), (0, 5, 0), offset=1.0, flipped=True)
        self.assertEqual(flipped, (tuple(-c for c in plain[0]), -plain[1]))
        self.assertEqual(plain, ((0.0, 1.0, 0.0), 6.0))

    def test_dragger_along_the_normal_reads_back_as_offset(self):
        self.assertAlmostEqual(reference_offset((0, 0, 1), (0, 0, 5), (0, 0, 1), 8.0), 3.0)
        self.assertAlmostEqual(reference_offset((0, 0, 1), (0, 0, 5), (0, 0, -1), -8.0, flipped=True), 3.0)
        self.assertIsNone(reference_offset((0, 0, 1), (0, 0, 5), (0, 1, 0), 8.0))

    def test_a_planar_face_pick(self):
        found = section_reference("Part::Feature", "Face6", _face("Plane", (0, 0, 1), (5, 5, 10)))
        self.assertEqual(found, ((0, 0, 1), (5, 5, 10)))
        self.assertIsNone(section_reference("Part::Feature", "Face1", _face("Cylinder", (1, 0, 0), (0, 0, 0))))
        self.assertIsNone(section_reference("Part::Feature", "Edge1"))

    def test_a_datum_plane_pick_uses_its_placement(self):
        tilt = lambda v: (0.0, -1.0, 0.0)  # noqa: E731
        self.assertEqual(section_reference("Part::DatumPlane", "", None, (tilt, (1.0, 2.0, 3.0))),
                         ((0.0, -1.0, 0.0), (1.0, 2.0, 3.0)))
        self.assertIsNone(section_reference("Part::Box", "", None, (tilt, (1.0, 2.0, 3.0))))

    def test_an_axis_aligned_picked_plane_cuts_as_that_axis(self):
        normal, distance = reference_plane((0, 0, -1), (0, 0, 7), offset=0.0)
        self.assertEqual(plane_of(normal, tuple(c * distance for c in normal)), (2, AXES[2], 7.0))

    def test_an_oblique_plane_cuts_by_point_and_normal(self):
        cut = oblique_cut(*reference_plane((1, 0, 1), (10, 0, 0)))
        flipped = oblique_cut(*reference_plane((1, 0, 1), (10, 0, 0), flipped=True))
        for got, want in zip(cut["point"], (5.0, 0.0, 5.0)):
            self.assertAlmostEqual(got, want)
        for a, b in zip(flipped["point"], cut["point"]):
            self.assertAlmostEqual(a, b)
        self.assertEqual(flipped["normal"], [-c for c in cut["normal"]])


class TestManipulatorStartsOnThePanelPlane(unittest.TestCase):
    """BUG-1251 (reopened): the manipulator's plane goes through the centre of the box it is given; the box
    is centred on the panel's plane, so a face at z = 20 stays Z at 20."""

    def test_scene_centre_moves_onto_the_plane(self):
        self.assertEqual(manip_centre((5.0, 5.0, 10.0), (0, 0, 1), 20.0), (5.0, 5.0, 20.0))
        x, y, z = manip_centre((0.0, 0.0, 0.0), (1, 0, 1), 10.0)
        self.assertAlmostEqual(x * S + z * S, 10.0)
        self.assertAlmostEqual(y, 0.0)

    def test_a_flipped_plane_is_the_same_plane(self):
        self.assertEqual(manip_centre((5.0, 5.0, 10.0), (0, 0, -1), -20.0), (5.0, 5.0, 20.0))


class TestPlaneMisses(unittest.TestCase):
    """BUG-2377: a body the plane misses is not sliced."""

    BOX = SimpleNamespace(XMin=0.0, XMax=10.0, YMin=0.0, YMax=20.0, ZMin=-5.0, ZMax=5.0)

    def test_an_axis_plane_through_the_box_hits(self):
        self.assertFalse(plane_misses(self.BOX, (0, 0, 1), 0.0))
        self.assertFalse(plane_misses(self.BOX, (0, 0, -1), 4.9))

    def test_an_axis_plane_beside_the_box_misses_on_either_side(self):
        self.assertTrue(plane_misses(self.BOX, (0, 0, 1), 5.5))
        self.assertTrue(plane_misses(self.BOX, (0, 0, 1), -5.5))
        self.assertTrue(plane_misses(self.BOX, (1, 0, 0), 10.01))

    def test_a_plane_touching_a_box_face_counts_as_a_hit(self):
        self.assertFalse(plane_misses(self.BOX, (0, 0, 1), 5.0))
        self.assertFalse(plane_misses(self.BOX, (0, 1, 0), 0.0))

    def test_an_oblique_plane_is_tested_against_every_corner(self):
        # x + y = c over the corners: 0, 10, 20, 30 times S (unit normal)
        self.assertFalse(plane_misses(self.BOX, (1, 1, 0), 29.0 * S))
        self.assertTrue(plane_misses(self.BOX, (1, 1, 0), 31.0 * S))
        self.assertTrue(plane_misses(self.BOX, (1, 1, 0), -1.0 * S))


class _Pool:
    """PreviewPool's contract: one request at a time; submit and cancel supersede; take returns the current answer
    once, and nothing after a cancel."""

    def __init__(self):
        self.generation, self.active, self.answers, self.requests = 0, None, {}, []

    def submit(self, key, request):
        self.cancel()
        self.active = SimpleNamespace(generation=self.generation, key=key)
        self.requests.append(request)
        return self.active

    def take(self, ticket, cache_success=True):
        if ticket is not self.active or ticket.generation != self.generation or ticket.key not in self.answers:
            return None
        self.active = None
        return self.answers.pop(ticket.key)

    def cancel(self):
        self.generation += 1
        self.active = None


class _Shape:
    def __init__(self, code):
        self.code, self.exports = code, 0

    def hashCode(self):  # noqa: N802 - FoamCAD API
        return self.code

    def exportBrep(self, path):  # noqa: N802 - FoamCAD API
        self.exports += 1
        Path(path).write_text("brep %s" % self.code)


class TestCapJobs(unittest.TestCase):
    """BUG-2377: caps computed in a worker; a newer plane cancels the job and its answer is never drawn."""

    def setUp(self):
        import json
        import tempfile
        from Gui.section_cap_jobs import CapJobs
        self.json = json
        self.folder = tempfile.TemporaryDirectory()
        self.pool = _Pool()
        self.jobs = CapJobs(self.pool, self.folder.name)
        self.landed = []

    def tearDown(self):
        self.folder.cleanup()

    def callback(self, generation, payload):
        self.landed.append((generation, payload))

    def test_the_answer_lands_once_with_its_generation(self):
        shape = _Shape(7)
        ticket = self.jobs.submit([("Body", shape)], (0, 0, 1), 5.0, 3, self.callback)
        request = self.json.loads((Path(self.pool.requests[-1]["source"]) / "preview.json").read_text())
        self.assertEqual((request["kind"], request["normal"], request["offset"]), ("section_cap", [0.0, 0.0, 1.0], 5.0))
        self.assertEqual(Path(request["bodies"][0]["brep"]).read_text(), "brep 7")
        self.assertTrue(self.jobs.poll())  # not answered yet: still out
        self.assertEqual(self.landed, [])
        self.pool.answers[ticket.key] = {"status": "PLANNED", "caps": {"Body": "cap"}}
        self.assertFalse(self.jobs.poll())
        self.assertEqual(self.landed, [(3, {"status": "PLANNED", "caps": {"Body": "cap"}})])
        self.assertFalse(Path(self.pool.requests[-1]["source"]).exists())  # the request folder is removed
        self.assertFalse(self.jobs.poll())
        self.assertEqual(len(self.landed), 1)

    def test_cancel_drops_the_answer(self):
        ticket = self.jobs.submit([("Body", _Shape(1))], (1, 0, 0), 0.0, 1, self.callback)
        self.jobs.cancel()
        self.pool.answers[ticket.key] = {"status": "PLANNED", "caps": {"Body": "stale"}}
        self.assertFalse(self.jobs.poll())
        self.assertEqual(self.landed, [])

    def test_a_new_plane_supersedes_the_old_job(self):
        shape = _Shape(1)
        old = self.jobs.submit([("Body", shape)], (1, 0, 0), 0.0, 1, self.callback)
        new = self.jobs.submit([("Body", shape)], (1, 0, 0), 2.0, 2, self.callback)
        self.pool.answers[old.key] = {"status": "PLANNED", "caps": {"Body": "old"}}
        self.pool.answers[new.key] = {"status": "PLANNED", "caps": {"Body": "new"}}
        self.jobs.poll()
        self.assertEqual(self.landed, [(2, {"status": "PLANNED", "caps": {"Body": "new"}})])
        self.assertEqual(shape.exports, 1)  # an unchanged shape is written once, not per plane

    def test_a_changed_shape_is_written_again(self):
        self.jobs.submit([("Body", _Shape(1))], (1, 0, 0), 0.0, 1, self.callback)
        first = self.jobs.breps["Body"][1]
        self.jobs.submit([("Body", _Shape(2))], (1, 0, 0), 0.0, 2, self.callback)
        self.assertNotEqual(self.jobs.breps["Body"][1], first)
        self.assertFalse(Path(first).exists())

    def test_the_panel_drops_an_answer_for_a_plane_it_left(self):
        source = (Path(__file__).resolve().parents[1] / "Gui" / "panel.py").read_text(encoding="utf-8")
        self.assertIn('if getattr(dock, "_foamcad_cap_run", 0) != generation or not dock._foamcad_cap.isChecked():',
                      source)
        self.assertIn("section_cap_jobs.cancel()", source)


class TestWorkerCaps(unittest.TestCase):
    """BUG-2377: the worker side (Host/preview_entry.section_caps) reads each shape once and reports a bad body."""

    def test_shapes_are_read_once_per_stamp_and_errors_are_kept(self):
        import importlib
        from unittest import mock
        reads = []

        class Shape:
            def read(self, path):
                reads.append(path)
                if path == "bad":
                    raise ValueError("unreadable")
                self.path = path

        def cap_brep(shape, normal, offset):
            return "%s@%s" % (shape.path, offset)
        entry = importlib.import_module("Host.preview_entry")
        with patch_modules({"Part": SimpleNamespace(Shape=Shape)}),                 mock.patch("foamcad.cad.section_cap.cap_brep", cap_brep):
            cache = {}
            request = {"bodies": [{"name": "A", "stamp": "a1", "brep": "a.brep"},
                                  {"name": "B", "stamp": "b1", "brep": "bad"}], "normal": [0, 0, 1], "offset": 2}
            first = entry.section_caps(request, cache)
            second = entry.section_caps(dict(request, offset=3), cache)
        self.assertEqual(first["caps"], {"A": "a.brep@2.0"})
        self.assertEqual(second["caps"], {"A": "a.brep@3.0"})
        self.assertIn("unreadable", second["errors"]["B"])
        self.assertEqual(reads.count("a.brep"), 1)
        self.assertEqual(first["status"], "PLANNED")


def _panel_function(name):
    """A pure function of ``Gui/panel.py`` (which needs FoamCAD and Qt to import), compiled on its own."""
    import ast
    source = (Path(__file__).resolve().parents[1] / "Gui" / "panel.py").read_text(encoding="utf-8")
    node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == name)
    namespace = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "panel.py", "exec"), namespace)
    return namespace[name]


class TestSectionStatusKeepsThePlane(unittest.TestCase):
    """BUG-2609: the cap's progress follows the plane readout; it never replaces it."""

    def setUp(self):
        self.status = _panel_function("section_status")

    def test_capped(self):
        self.assertEqual(self.status("plane: +X at 7.000 mm", "Capped 1 of 1 bodies"),
                         "plane: +X at 7.000 mm — Capped 1 of 1 bodies")

    def test_capping(self):
        self.assertEqual(self.status("plane: +Z at 12.000 mm", "capping…"),
                         "plane: +Z at 12.000 mm — capping…")

    def test_no_cap_is_the_plane_alone(self):
        self.assertEqual(self.status("plane: -Y at 3.500 mm"), "plane: -Y at 3.500 mm")

    def test_every_cap_status_in_the_panel_goes_through_it(self):
        source = (Path(__file__).resolve().parents[1] / "Gui" / "panel.py").read_text(encoding="utf-8")
        start = source.index("def _add_section_caps(")
        body = source[start:source.index("\ndef ", start + 10)]
        self.assertNotIn("_foamcad_status.setText(", body, "a cap status that drops the plane readout")
        self.assertIn('_cap_status(dock, tr("capping\u2026"))', body)


class TestSectionDraggerReachesPastTheBody(unittest.TestCase):
    """BUG-2610: the jack must reach past the scene box, or the body in front of it takes every click."""

    #: The jack's reach each way per unit of scale, as a fraction of the box size: measured live on build 8
    #: (scale 0.15 on a 20 mm box gave a 4.65 mm wide jack: 0.116 of the box each way, 0.775 per unit scale).
    REACH_PER_SCALE = 0.775

    def test_the_jack_reaches_past_half_the_box(self):
        import ast
        source = (Path(__file__).resolve().parents[1] / "Gui" / "panel.py").read_text(encoding="utf-8")
        scale = next(ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n, ast.Assign)
                     and any(getattr(t, "id", "") == "SECTION_DRAGGER_SCALE" for t in n.targets))
        self.assertGreater(scale * self.REACH_PER_SCALE, 0.5, "the jack stays inside the box it is centred in")
        self.assertIn("SECTION_DRAGGER_SCALE)", source[source.index("def _place_section_manip("):])


class TestSectionHasNoLocklessDraggerCallback(unittest.TestCase):
    """BUG-2589/BUG-2631: a pivy dragger callback runs without the interpreter lock (LIVE-001); a real release
    faulted in PyObject_Malloc. Every Gui module registers through view.addDraggerCallback, never on the dragger."""

    DIRECT = ("addStartCallback", "addMotionCallback", "addFinishCallback", "addValueChangedCallback",
              "addOtherEventCallback")

    def test_no_gui_module_registers_a_callback_on_a_dragger(self):
        import ast
        direct = []
        for path in sorted((Path(__file__).resolve().parents[1] / "Gui").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            direct += ["%s:%d" % (path.name, n.lineno) for n in ast.walk(tree) if isinstance(n, ast.Call)
                       and getattr(n.func, "attr", "") in self.DIRECT]
        self.assertEqual(direct, [], "pivy dragger callbacks registered without the lock (use the view's "
                                     "addDraggerCallback): %s" % direct)


class TestDegenerateDragKeepsThePlane(unittest.TestCase):
    """BUG-3511: the dragger's field sensor can report a zero normal mid-drag; plane_from_coin raised ValueError
    ("the section normal has zero length") out of the sensor callback. The panel now keeps its last valid plane."""

    def test_usable_plane(self):
        from foamcad.cad.section_cap import usable_plane
        self.assertTrue(usable_plane((0, 0, 1), 5.0))
        self.assertTrue(usable_plane((0.3, -0.2, 0.9), -12.0))
        self.assertFalse(usable_plane((0, 0, 0), 5.0))
        self.assertFalse(usable_plane((float("nan"), 0, 1), 0.0))
        self.assertFalse(usable_plane((0, 0, 1), float("inf")))
        self.assertFalse(usable_plane((0, 0), 1.0))

    def test_a_zero_normal_drag_does_not_raise_or_move_the_panel(self):
        dragged = _panel_function("_section_dragged")
        plane = SimpleNamespace(getNormal=lambda: SimpleNamespace(getValue=lambda: (0.0, 0.0, 0.0)),
                                getDistanceFromOrigin=lambda: 0.0)
        dock = SimpleNamespace(_foamcad_clip=SimpleNamespace(plane=SimpleNamespace(getValue=lambda: plane)),
                               _foamcad_plane_set=((0.0, 0.0, 1.0), 5.0))
        dragged(dock)  # raised ValueError before the fix
        self.assertEqual(dock._foamcad_plane_set, ((0.0, 0.0, 1.0), 5.0))


if __name__ == "__main__":
    unittest.main()
