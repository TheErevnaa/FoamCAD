# SPDX-License-Identifier: LGPL-2.1-or-later
"""R5 P15: what the status bar's measurement zone says about a pick.

The zone reads the live selection, which needs a GUI session. What is testable
-- and what was never tested while this logic lived inside `statusbar.py` -- is
the part that decides what a pick *reads as*: which number, which unit, and
whether a radius belongs in the line at all.

Those are the rules a measurement zone gets wrong quietly. A radius reported
for a plane, an area labelled mm, a zero printed as a measurement: each looks
like a working readout and each is a false statement about the user's part.
Everything above `measure_zone`'s runtime divider is duck-typed, so the stubs
below drive all of it on a bare interpreter.
"""

from __future__ import annotations

import ast
import math
import sys
import unittest
from pathlib import Path


_HERE = Path(__file__).resolve().parent
_MODULE = _HERE.parent
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(_MODULE / "Gui"))

from measure_zone import (  # noqa: E402
    EMPTY,
    JOIN,
    PREFIX,
    describe,
    describe_distance,
    describe_shape,
    BODY_INLINE_FACES,
    describe_subobject,
    number,
    radius_of,
    with_radius,
)


def setUpModule():  # noqa: N802 - unittest's name
    """The texts below are millimetres with two decimals, whatever unit system a test before this file left."""
    import measure_zone

    saved = measure_zone.UNIT[0], measure_zone.DECIMALS[0]
    measure_zone.UNIT[0], measure_zone.DECIMALS[0] = measure_zone._millimetres, 2

    def restore():
        measure_zone.UNIT[0], measure_zone.DECIMALS[0] = saved
    unittest.addModuleCleanup(restore)


class _Round:
    """A surface or curve that knows its radius, as OCCT's do."""

    def __init__(self, radius):
        self.Radius = radius


class _Sub:
    """One picked sub-shape."""

    def __init__(self, shape_type, **kwargs):
        self.ShapeType = shape_type
        for name, value in kwargs.items():
            setattr(self, name, value)


class _Point:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _Shape:
    def __init__(self, volume=0.0, area=0.0, null=False):
        self.Volume = volume
        self.Area = area
        self._null = null

    def isNull(self):  # noqa: N802 - FoamCAD API
        return self._null


def _face(area, radius=None):
    sub = _Sub("Face", Area=area)
    if radius is not None:
        sub.Surface = _Round(radius)
    return sub


def _edge(length, radius=None):
    sub = _Sub("Edge", Length=length)
    if radius is not None:
        sub.Curve = _Round(radius)
    return sub


class TestTheNumberFormat(unittest.TestCase):
    def test_kernel_round_off_reads_as_zero(self):  # PLAN-027 BUG-3573
        from measure_zone import quantity
        self.assertEqual(quantity(1.42e-14), "0.00 mm")

    def test_fixed_decimals_never_exponent(self):
        # PLAN-021 A4-05: "%.4g" printed a 50 mm cube as "1.25e+05 mm³".
        self.assertEqual(number(254.46900494), "254.47")
        self.assertEqual(number(9), "9.00")
        self.assertEqual(number(125000.0), "125000.00")
        self.assertEqual(number(12345.6), "12345.60")
        self.assertEqual(number(0.00012345), "0.000123")

    def test_a_reading_that_is_not_a_number_is_not_printed(self):
        # A zone that printed "nan mm" would be stating a measurement it does
        # not have; the caller drops the phrase entirely instead.
        for value in (None, "", "abc", float("nan"), float("inf")):
            self.assertEqual(number(value), "", repr(value))


class TestWhichThingsHaveARadius(unittest.TestCase):
    """The engine's rule, mirrored: ask the geometry whether it has one."""

    def test_a_cylindrical_face_has_one(self):
        self.assertEqual(radius_of(_face(254.5, radius=9.0)), 9.0)

    def test_a_circular_edge_has_one(self):
        self.assertEqual(radius_of(_edge(56.5, radius=9.0)), 9.0)

    def test_a_plane_has_none(self):
        self.assertIsNone(radius_of(_face(100.0)))
        self.assertIsNone(radius_of(_Sub("Face", Surface=object())))

    def test_a_degenerate_radius_is_no_radius(self):
        # Zero is not a hole, and a negative or unreadable one is a broken
        # read rather than a measurement.
        for value in (0.0, -3.0, None, "nine", float("nan")):
            self.assertIsNone(radius_of(_face(1.0, radius=value)), repr(value))

    def test_the_radius_follows_the_reading_it_belongs_to(self):
        self.assertEqual(
            with_radius("Δ area 254.5 mm²", _face(254.5, radius=9.0)),
            "Δ area 254.5 mm²" + JOIN + "R 9.00 mm",
        )

    def test_nothing_is_appended_to_nothing(self):
        self.assertEqual(with_radius("", _face(1.0, radius=9.0)), "")


class TestWhatOnePickReadsAs(unittest.TestCase):
    def test_a_face_reads_as_its_area(self):
        self.assertEqual(describe_subobject(_face(600.0)), "Δ area 600.00 mm²")

    def test_an_edge_reads_as_its_length(self):
        self.assertEqual(describe_subobject(_edge(40.0)), "Δ length 40.00 mm")

    def test_a_vertex_reads_as_its_position(self):
        vertex = _Sub("Vertex", Point=_Point(1.0, 2.5, -3.0))
        self.assertEqual(describe_subobject(vertex), "Δ (1.00, 2.50, -3.00) mm")

    def test_a_round_face_reads_as_its_area_and_its_radius(self):
        # P15's gap. The area still leads: the radius is added, not swapped in.
        self.assertEqual(
            describe_subobject(_face(254.469, radius=9.0)),
            "Δ area 254.47 mm²" + JOIN + "R 9.00 mm",
        )

    def test_a_circular_edge_reads_as_its_length_and_its_radius(self):
        self.assertEqual(
            describe_subobject(_edge(56.5487, radius=9.0)),
            "Δ length 56.55 mm" + JOIN + "R 9.00 mm",
        )

    def test_every_reading_carries_its_unit(self):
        for sub, unit in (
            (_face(1.0), "mm²"), (_edge(1.0), "mm"),
            (_Sub("Vertex", Point=_Point(0.0, 0.0, 0.0)), "mm"),
        ):
            self.assertTrue(describe_subobject(sub).endswith(unit))

    def test_a_face_is_not_asked_for_a_length(self):
        # A face's boundary has a length; reporting it would answer a question
        # nobody asked. The kind comes from ShapeType, not from what happens to
        # be readable on the object.
        both = _Sub("Face", Area=600.0, Length=98.0)
        self.assertEqual(describe_subobject(both), "Δ area 600.00 mm²")

    def test_a_pick_with_nothing_readable_reads_as_nothing(self):
        self.assertEqual(describe_subobject(_Sub("Face")), "")
        self.assertEqual(describe_subobject(_Sub("Edge")), "")
        self.assertEqual(describe_subobject(_Sub("Vertex")), "")
        self.assertEqual(describe_subobject(object()), "")


def _closest(p, q):
    """A distToShape that returns the closest points *p*, *q*."""
    return lambda other: (math.dist(p, q), [(_Point(*p), _Point(*q))], [])


_Plane = type("Plane", (), {})  # the kernel reads the surface class name


class TestTwoPicks(unittest.TestCase):
    def test_two_picks_read_as_the_span_between_them(self):
        left = _Sub("Vertex", Point=_Point(0.0, 0.0, 0.0), distToShape=_closest((0, 0, 0), (3, 4, 0)))
        right = _Sub("Vertex", Point=_Point(3.0, 4.0, 0.0))
        self.assertEqual(describe_distance(left, right), "Δ distance 5.00 mm")

    def test_offset_parallel_faces_read_the_minimum_not_the_centroids(self):
        # PLAN-021 A4-05: 10 mm apart, 30 mm sideways; centroid to centroid is 31.62.
        left = _Sub("Face", CenterOfMass=_Point(0.0, 0.0, 0.0), Surface=_Plane(),
                    ParameterRange=(0, 1, 0, 1), normalAt=lambda u, v: _Point(0.0, 0.0, 1.0),
                    distToShape=_closest((5, 0, 0), (5, 0, 10)))
        right = _Sub("Face", CenterOfMass=_Point(30.0, 0.0, 10.0), Surface=_Plane(),
                     ParameterRange=(0, 1, 0, 1), normalAt=lambda u, v: _Point(0.0, 0.0, -1.0))
        self.assertEqual(describe_distance(left, right), "Δ distance 10.00 mm" + JOIN + "∠ 0.00°")

    def test_a_pick_that_cannot_be_read_gives_no_span(self):
        left = _Sub("Vertex", Point=_Point(0.0, 0.0, 0.0))
        self.assertEqual(describe_distance(left, _Sub("Face")), "")


class TestABodyLevelPick(unittest.TestCase):
    def test_a_solid_reads_as_its_volume(self):
        self.assertEqual(describe_shape(_Shape(volume=1000.0, area=600.0)),
                         "Δ volume 1000.00 mm³")

    def test_a_shell_reads_as_its_area(self):
        # No volume is not zero size; the narrower true answer is given.
        self.assertEqual(describe_shape(_Shape(volume=0.0, area=600.0)),
                         "Δ area 600.00 mm²")

    def test_a_large_body_is_not_integrated(self):
        # BUG-2555: the pavilion's Volume held the GUI thread 1.5 s per whole-body selection
        class _Box:
            XLength, YLength, ZLength = 1200.0, 800.0, 400.0

        class _Large(_Shape):
            Faces = [object()] * (BODY_INLINE_FACES + 1)
            BoundBox = _Box()

            def __init__(self):
                self._null = False

            @property
            def Volume(self):  # noqa: N802 - FoamCAD API
                raise AssertionError("integrated on the GUI thread")

            Area = Volume

        self.assertEqual(describe_shape(_Large()),
                         "Δ box 1200.00 mm × 800.00 mm × 400.00 mm" + JOIN + "%d faces" % (BODY_INLINE_FACES + 1))

    def test_a_large_body_counts_its_faces_without_building_them(self):
        # BUG-4513: len(shape.Faces) built 2172 Python faces (30-45 ms) twice per whole-pavilion pick
        class _Box:
            XLength, YLength, ZLength = 1200.0, 800.0, 400.0

        class _Large(_Shape):
            BoundBox = _Box()

            def __init__(self):
                self._null = False

            @property
            def Faces(self):  # noqa: N802 - FoamCAD API
                raise AssertionError("every face built to count them")

            def countSubElements(self, kind):  # noqa: N802 - FoamCAD API
                return 2172 if kind == "Face" else 0

        self.assertEqual(describe_shape(_Large()),
                         "Δ box 1200.00 mm × 800.00 mm × 400.00 mm" + JOIN + "2172 faces")

    def test_an_empty_shape_reads_as_nothing(self):
        self.assertEqual(describe_shape(_Shape()), "")
        self.assertEqual(describe_shape(_Shape(volume=1.0, null=True)), "")
        self.assertEqual(describe_shape(None), "")


class _Held:
    """An object's Shape as FoamCAD hands it out: a new wrapper per read, the same OCCT shape underneath."""

    def __init__(self, tshape):
        self.tshape = tshape

    def isSame(self, other):  # noqa: N802 - FoamCAD API
        return self.tshape == other.tshape


class TestTheReadingIsKeptForTheSamePicks(unittest.TestCase):
    """BUG-4513: the zone was read again (70-120 ms on the pavilion) on every selection change and every status tick
    after any model change; the same picks of the same shapes, in the same units, now read once."""

    def setUp(self):
        import types
        from unittest import mock

        import measure_zone
        from _module_stubs import patch_modules

        self.zone = measure_zone
        reading = getattr(measure_zone, "_LAST_READING", [None])
        saved = (measure_zone.DECIMALS[0], measure_zone.UNIT[0], reading[0], measure_zone._LAST_TOOLTIP[0])

        def restore():
            measure_zone.DECIMALS[0], measure_zone.UNIT[0], reading[0], measure_zone._LAST_TOOLTIP[0] = saved
        self.addCleanup(restore)
        reading[0] = None
        self.decimals, self.tshape, self.selected = [2], ["A"], []
        app = types.ModuleType("FoamApp")
        app.ParamGet = lambda _path: types.SimpleNamespace(GetInt=lambda _name, _default: self.decimals[0])
        app.Units = types.SimpleNamespace(getSchema=lambda: 0)
        gui = types.ModuleType("FoamGui")
        gui.Selection = types.SimpleNamespace(getSelectionEx=lambda: self.selected)
        modules = patch_modules({"FoamApp": app, "FoamGui": gui})
        modules.start()
        self.addCleanup(modules.stop)
        self.calls = []
        describe = mock.patch.object(measure_zone, "describe", side_effect=lambda *a: self.calls.append(a) or "Δ x")
        describe.start()
        self.addCleanup(describe.stop)

    def _pick(self, shape=True):
        obj = types_namespace(Shape=_Held(self.tshape[0]) if shape else None)
        return types_namespace(Object=obj, DocumentName="D", ObjectName="Box", SubElementNames=("Face1",),
                               SubObjects=[_face(10.0)])

    def _read(self):
        self.selected[:] = [self._pick()]
        return self.zone.measurement_text()

    def test_the_same_pick_of_the_same_shape_reads_once(self):
        self.assertEqual((self._read(), self._read()), ("Δ x", "Δ x"))
        self.assertEqual(len(self.calls), 1)

    def test_a_changed_shape_reads_again(self):
        self._read()
        self.tshape[0] = "B"                 # recomputed or moved: another OCCT shape
        self._read()
        self.assertEqual(len(self.calls), 2)

    def test_other_units_read_again(self):
        self._read()
        self.decimals[0] = 4
        self._read()
        self.assertEqual(len(self.calls), 2)

    def test_another_pick_reads_again(self):
        self._read()
        self.selected[:] = [self._pick()]
        self.selected[0].SubElementNames = ("Face2",)
        self.zone.measurement_text()
        self.assertEqual(len(self.calls), 2)

    def test_a_pick_without_a_shape_of_its_own_is_always_read(self):
        for _ in range(2):
            self.selected[:] = [self._pick(shape=False)]
            self.zone.measurement_text()
        self.assertEqual(len(self.calls), 2)


class TestALargeTotalAreaReadsOnAThread(unittest.TestCase):
    """BUG-4518: the chip integrated the areas of five pavilion faces (two bounded by ~1000 B-splines, 420-430 ms
    each) on the GUI thread: 1.1-1.7 s. Faces with large boundaries (an OCCT edge count) now integrate on a thread;
    the chip says the total is being read, then reads it from the kernel's face table with the same text."""

    def setUp(self):
        import threading

        import measure_zone
        from foamcad.cad import measure_ext

        self.zone = measure_zone
        table = getattr(measure_ext, "AREAS", None)
        if table is not None:
            table.clear()
            self.addCleanup(table.clear)
        late = getattr(measure_zone, "_LATE_AREAS", [None])
        saved = late[0]
        self.addCleanup(lambda: late.__setitem__(0, saved))
        self.late = late
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)
        self.reads = []

    def faces(self, edges, areas=(1.0, 2.0, 3.0)):
        import threading

        test = self

        class Face:
            ShapeType = "Face"

            def __init__(self, tshape, area):
                self.tshape, self.area = tshape, area

            def countSubElements(self, kind):  # noqa: N802 - Part API
                return edges if kind == "Edge" else 1

            @property
            def Area(self):  # noqa: N802 - Part API
                test.reads.append(threading.current_thread().name)
                test.gate.wait(5.0)
                return self.area

            def hashCode(self):  # noqa: N802 - Part API
                return id(self.tshape)

            def isSame(self, other):  # noqa: N802 - Part API
                return getattr(other, "tshape", None) is self.tshape

        tshapes = [object() for _ in areas]
        return lambda: [Face(t, a) for t, a in zip(tshapes, areas)]

    def test_large_boundaries_are_read_off_the_calling_thread(self):
        picks = self.faces(edges=991)
        self.assertTrue(self.zone.areas_pending(picks(), wait=0.01))
        thread = self.late[0][1]
        self.assertTrue(self.zone.areas_pending(picks(), wait=0.01), "still reading the same picks")
        self.assertIs(self.late[0][1], thread, "one thread for the same picks")
        self.gate.set()
        thread.join(5.0)
        self.assertFalse(self.zone.areas_pending(picks()))
        self.assertEqual(describe(picks()), "Δ total area 6.00 mm² (3 faces)")
        self.assertEqual(self.reads, ["FoamCAD-chip-area"] * 3, "each face integrated once, on the thread")

    def test_an_unreadable_area_does_not_keep_the_chip_waiting(self):
        self.gate.set()
        picks = self.faces(edges=991, areas=(1.0, None, 3.0))  # float(None): the thread cannot read Face2
        self.zone.areas_pending(picks(), wait=5.0)
        thread = self.late[0][1]
        thread.join(5.0)
        self.assertFalse(self.zone.areas_pending(picks()), "a second thread for the same picks")
        self.assertIs(self.late[0][1], thread)

    def test_small_boundaries_read_at_once(self):
        self.gate.set()
        picks = self.faces(edges=3)
        self.assertFalse(self.zone.areas_pending(picks()))
        self.assertIsNone(self.late[0])
        self.assertEqual(describe(picks()), "Δ total area 6.00 mm² (3 faces)")

    def test_what_the_chip_says_meanwhile(self):
        self.assertEqual(self.zone.describe_area_pending(5), "Δ total area: reading… (5 faces)")

    def test_a_pending_reading_is_not_kept(self):
        import types
        from unittest import mock

        from _module_stubs import patch_modules

        app = types.ModuleType("FoamApp")
        app.ParamGet = lambda _path: types.SimpleNamespace(GetInt=lambda _name, _default: 2)
        app.Units = types.SimpleNamespace(getSchema=lambda: 0)
        gui = types.ModuleType("FoamGui")
        shape = _Held("A")
        pick = types_namespace(Object=types_namespace(Shape=shape), DocumentName="D", ObjectName="Box",
                               SubElementNames=("Face1", "Face2", "Face3"), SubObjects=[])
        gui.Selection = types.SimpleNamespace(getSelectionEx=lambda: [pick])
        modules = patch_modules({"FoamApp": app, "FoamGui": gui})
        modules.start()
        self.addCleanup(modules.stop)
        saved, units = self.zone._LAST_READING[0], self.zone.UNIT[0]
        self.addCleanup(lambda: self.zone._LAST_READING.__setitem__(0, saved))
        self.addCleanup(lambda: self.zone.UNIT.__setitem__(0, units))  # measurement_text installs the application's
        self.zone._LAST_READING[0] = None
        calls = []

        def pending(_selected):
            calls.append(1)
            self.zone._PENDING[0] = True
            return "Δ total area: reading… (3 faces)"

        with mock.patch.object(self.zone, "_read_selection", side_effect=pending):
            for _ in range(2):
                self.zone.measurement_text()
                self.assertTrue(self.zone.measurement_pending())
        self.assertEqual(len(calls), 2, "a pending text would stay on the chip")


def types_namespace(**kwargs):
    import types

    return types.SimpleNamespace(**kwargs)


class TestTheZonesWholeText(unittest.TestCase):
    def test_one_subelement_wins_over_the_body(self):
        text = describe([_face(600.0)], [_Shape(volume=1000.0)])
        self.assertEqual(text, "Δ area 600.00 mm²")

    def test_a_body_pick_falls_through_to_the_shape(self):
        self.assertEqual(describe([], [_Shape(volume=1000.0)]), "Δ volume 1000.00 mm³")

    def test_three_vertices_have_no_single_answer(self):
        # Three points have three pairwise distances. Reporting one of them
        # would look authoritative about an arbitrary choice.
        picks = [_Sub("Vertex", Point=_Point(float(i), 0.0, 0.0)) for i in range(3)]
        self.assertEqual(describe(picks), EMPTY)

    def test_three_edges_read_their_total_length(self):
        # PLAN-021 A4-05: N edges sum, as SpaceClaim and SolidWorks do.
        self.assertEqual(describe([_edge(10.0), _edge(20.0), _edge(30.5)]),
                         "Δ total length 60.50 mm (3 edges)")

    def test_three_faces_read_their_total_area(self):
        self.assertEqual(describe([_face(1.0), _face(2.0), _face(3.0)]),
                         "Δ total area 6.00 mm² (3 faces)")

    def test_nothing_selected_says_so_without_claiming_a_zero(self):
        self.assertEqual(describe(), EMPTY)
        self.assertEqual(describe([], []), EMPTY)
        self.assertEqual(EMPTY, PREFIX + " —")

    def test_two_bodies_read_the_distance_between_them(self):
        # PLAN-021 A4-05: the minimum distance between two selected bodies.
        left, right = _Shape(volume=1.0), _Shape(volume=2.0)
        left.ShapeType = right.ShapeType = "Solid"
        left.distToShape = _closest((0, 0, 0), (0, 0, 2.5))
        self.assertEqual(describe([], [left, right]), "Δ distance 2.50 mm")

    def test_two_unreadable_bodies_read_as_nothing(self):
        self.assertEqual(describe([], [_Shape(volume=1.0), _Shape(volume=2.0)]), EMPTY)

    def test_a_large_pair_leaves_the_minimum_to_measure(self):
        surface = type("BSplineSurface", (), {"NbUPoles": 80, "NbVPoles": 80})()
        left = _Sub("Face", CenterOfMass=_Point(0.0, 0.0, 0.0), Surface=surface)
        right = _Sub("Vertex", Point=_Point(0.0, 0.0, 5.0))
        self.assertEqual(describe([left, right]), "Δ centres 5.00 mm (min: use Measure)")


class TestTheZoneStaysAReadout(unittest.TestCase):
    """Structural: no geometry built, and nothing that can break a pick."""

    def setUp(self):
        self.source = (_MODULE / "Gui" / "measure_zone.py").read_text(encoding="utf-8")
        self.tree = ast.parse(self.source)

    def test_the_module_needs_no_application_to_import(self):
        module_level = {
            alias.name
            for node in self.tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        self.assertFalse(module_level & {"FoamApp", "FoamGui"})
        self.assertIn("import FoamGui", self.source, "the runtime half vanished")

    def test_the_zone_writes_nothing_and_builds_nothing(self):
        for forbidden in ("import Part", "recompute(", "openTransaction", ".Shape ="):
            self.assertNotIn(forbidden, self.source)

    def test_a_failed_read_cannot_break_the_selection(self):
        # This runs from a selection observer; an exception escaping it would
        # surface to the user as a broken pick.
        runtime = ""
        for node in ast.walk(self.tree):
            if isinstance(node, ast.FunctionDef) and node.name == "measurement_text":
                runtime = ast.unparse(node)
        self.assertIn("except Exception", runtime)
        self.assertIn("return EMPTY", runtime)

    def test_the_radius_rule_is_the_engines_rule(self):
        # `direct/handlers.py` decides a face is round by asking its surface
        # for a radius. Two different rules would put two numbers on screen
        # with no way to tell which one is wrong.
        engine = (_MODULE / "foamcad" / "direct" / "handlers.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('hasattr(surface, "Radius")', engine)
        self.assertIn('hasattr(geometry, "Radius")', self.source)

    def test_the_status_bar_has_one_implementation(self):
        # The phrasing used to live in `statusbar.py`. A copy left behind there
        # would drift, and the bar is where the user reads the number.
        bar = (_MODULE / "Gui" / "statusbar.py").read_text(encoding="utf-8")
        self.assertIn("from .measure_zone import measurement_text", bar)
        for gone in ("sub.Area", "sub.Length", "Δ volume"):
            self.assertNotIn(gone, bar, "%s survived in statusbar.py" % gone)


if __name__ == "__main__":
    unittest.main()
