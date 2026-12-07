# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.CAMERA.SET/GET/DELETE/SOLVE: named exact cameras on the document and the photo-match solve.

Runs without FoamCAD (fake document). The headless render itself is covered by test_render.py on triangles;
CAD.CAMERA.RENDER needs Part and is a native check.
"""

from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import camera as cam  # noqa: E402
from foamcad.cad import camera_ops as ops  # noqa: E402
from foamcad.cad import render  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402


class Obj:
    def __init__(self, name):
        self.Name, self.PropertiesList, self.Visibility = name, ["Label", "Visibility"], True

    def addProperty(self, _type, name, *_args):
        self.PropertiesList.append(name)
        setattr(self, name, "")

    def setPropertyStatus(self, *_args):
        pass


class Doc:
    Name = "D"

    def __init__(self):
        self.Meta = {}
        self.Objects = []

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)

    def addObject(self, _type, name):
        self.Objects.append(Obj(name))
        return self.Objects[-1]


def run(doc, handler, op, **params):
    command = Command(op, Actor.USER, Source.API, SemanticId.new(IdKind.REVISION), op + "-t", params)
    ctx = HandlerContext(command=command, revision=types.SimpleNamespace(body_inventory={}),
                         regions=types.SimpleNamespace(), policy=types.SimpleNamespace(), document=doc)
    handler(ctx)
    return ctx.artifacts[-1].payload


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()

    def test_set_then_get_round_trips_the_exact_camera(self):
        out = run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="Hero", eye=[100, -200, 50],
                  target=[0, 0, 10], fov=30, width=800, height=600)
        self.assertEqual(out["camera"]["fov"], 30)
        got = run(self.doc, ops.get_camera, "CAD.CAMERA.GET", name="Hero")
        self.assertEqual(got["cameras"]["Hero"]["camera"]["eye"], [100, -200, 50])
        self.assertEqual(got["cameras"]["Hero"]["camera"]["width"], 800)

    def test_scale_sets_pixels_per_mm(self):
        run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="Top", eye=[0, 0, 500], target=[0, 0, 0],
            up=[0, 1, 0], projection="orthographic", scale=4.0, width=400, height=300)
        stored = ops.load_store(self.doc)["Top"]["camera"]
        self.assertAlmostEqual(cam.Camera.from_dict(stored).scale_at_target, 4.0, places=6)

    def test_set_from_existing_changes_only_given_fields(self):
        run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="A", eye=[10, 0, 0], target=[0, 0, 0], fov=50)
        run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="B", **{"from": "A"}, fov=20)
        a = ops.load_store(self.doc)
        self.assertEqual(a["B"]["camera"]["eye"], a["A"]["camera"]["eye"])
        self.assertEqual(a["B"]["camera"]["fov"], 20)
        self.assertEqual(a["A"]["camera"]["fov"], 50)

    def test_focal_length_replaces_fov(self):
        run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="A", eye=[10, 0, 0], target=[0, 0, 0], fov=50)
        run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="A", focal_length=48)
        stored = ops.load_store(self.doc)["A"]["camera"]
        self.assertAlmostEqual(stored["fov"], cam.fov_from_focal(48), places=6)

    def test_bad_input_is_refused_with_a_reason(self):
        with self.assertRaisesRegex(GeometryError, "eye"):
            run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="A")
        with self.assertRaisesRegex(GeometryError, "eye and target"):
            run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="A", eye=[0, 0, 0])
        with self.assertRaisesRegex(GeometryError, "no camera 'X'"):
            run(self.doc, ops.get_camera, "CAD.CAMERA.GET", name="X")

    def test_delete(self):
        run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="A", eye=[10, 0, 0], target=[0, 0, 0])
        out = run(self.doc, ops.delete_camera, "CAD.CAMERA.DELETE", name="A")
        self.assertEqual(out["names"], [])
        with self.assertRaises(GeometryError):
            run(self.doc, ops.delete_camera, "CAD.CAMERA.DELETE", name="A")

    def test_damaged_store_reads_empty(self):
        self.doc.Meta[ops.STORE_KEY] = "{not json"
        self.assertEqual(ops.load_store(self.doc), {})
        self.assertEqual(ops.load_store(self.doc.Meta), {})

    def test_store_is_a_hidden_object_not_meta(self):
        """BUG-3070: Meta is not undoable; the store is a property of a hidden object, so a transaction records it."""
        run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="A", eye=[10, 0, 0], target=[0, 0, 0])
        self.assertNotIn(ops.STORE_KEY, self.doc.Meta)
        obj = self.doc.getObject(ops.STORE_OBJECT)
        self.assertIsNotNone(obj)
        self.assertFalse(obj.Visibility)
        self.assertIn("A", getattr(obj, ops.STORE_PROPERTY))

    def test_cameras_of_an_older_file_stay_readable_and_are_carried_over(self):
        self.doc.Meta[ops.STORE_KEY] = '{"Old": {"camera": {"eye": [0, 0, 9], "target": [0, 0, 0]}}}'
        self.assertEqual(sorted(ops.load_store(self.doc)), ["Old"])
        run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="New", eye=[10, 0, 0], target=[0, 0, 0])
        self.assertEqual(sorted(ops.load_store(self.doc)), ["New", "Old"])
        # Meta is untouched: Undo of the first store removes the object and the older cameras read again.
        self.assertIn("Old", self.doc.Meta[ops.STORE_KEY])
        self.doc.Objects.clear()
        self.assertEqual(sorted(ops.load_store(self.doc)), ["Old"])


_ORTHO_FRONT = ("#Inventor V2.1 ascii\n\n\nOrthographicCamera {\n  viewportMapping ADJUST_CAMERA\n"
                "  position 0 -100 0\n  orientation 1 0 0  1.5707964\n  nearDistance 1\n  farDistance 200\n"
                "  aspectRatio 1\n  focalDistance 100\n  height 50\n\n}\n")


class NamedViewStoreTests(unittest.TestCase):
    """BUG-2779 / BUG-2855: a named view is a document camera; Save View's draw style and shown objects ride on
    the same record (CAD.CAMERA.SET view=), rename is one SET (rename_from=), and the views an older file kept
    in Meta (FoamCAD.NamedViews) read as cameras."""

    def setUp(self):
        self.doc = Doc()

    def save(self, name="Front", **extra):
        return run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name=name, eye=[0, -100, 0], target=[0, 0, 0],
                   **extra)

    def test_the_view_state_is_stored_with_the_camera(self):
        out = self.save(view={"style": "Wireframe", "hidden": ["B", "A"], "shown": ["C"]})
        self.assertEqual(out["view"], {"style": "Wireframe", "hidden": ["A", "B"], "shown": ["C"]})
        entry = ops.load_store(self.doc)["Front"]
        self.assertEqual(entry["view"]["style"], "Wireframe")
        self.assertEqual(entry["camera"]["eye"], [0, -100, 0])

    def test_an_update_keeps_the_view_state_and_false_removes_it(self):
        self.save(view={"style": "Shaded"})
        run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="Front", fov=20)
        self.assertEqual(ops.load_store(self.doc)["Front"]["view"], {"style": "Shaded"})
        run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="Front", view=False)
        self.assertNotIn("view", ops.load_store(self.doc)["Front"])

    def test_a_bad_view_state_is_refused_with_a_reason(self):
        for view, text in (({"style": "Cartoon"}, "style"), ({"hidden": "A"}, "hidden"),
                           ({"colour": 1}, "colour"), ("Shaded", "view")):
            with self.subTest(view=view):
                with self.assertRaisesRegex(GeometryError, text):
                    self.save(view=view)
        self.assertEqual(ops.load_store(self.doc), {})

    def test_rename_moves_the_whole_record(self):
        self.save(view={"style": "Shaded"})
        out = run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="Side", rename_from="Front")
        store = ops.load_store(self.doc)
        self.assertEqual(sorted(store), ["Side"])
        self.assertEqual(store["Side"]["view"], {"style": "Shaded"})
        self.assertEqual(store["Side"]["camera"]["eye"], [0, -100, 0])
        self.assertEqual(out["renamed_from"], "Front")

    def test_rename_refuses_a_missing_view_or_a_taken_name(self):
        self.save("A")
        self.save("B")
        with self.assertRaisesRegex(GeometryError, "no camera 'X'"):
            run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="C", rename_from="X")
        with self.assertRaisesRegex(GeometryError, "already"):
            run(self.doc, ops.set_camera, "CAD.CAMERA.SET", name="B", rename_from="A")
        self.assertEqual(sorted(ops.load_store(self.doc)), ["A", "B"])

    def test_inventor_text_reads_as_a_camera(self):
        stored = ops.camera_from_inventor(_ORTHO_FRONT, 800, 600)
        camera = cam.Camera.from_dict(stored)
        self.assertEqual(camera.projection, "orthographic")
        for got, want in zip(camera.eye, (0, -100, 0)):
            self.assertAlmostEqual(got, want, places=4)
        for got, want in zip(camera.target, (0, 0, 0)):
            self.assertAlmostEqual(got, want, places=4)
        for got, want in zip(camera.up, (0, 0, 1)):
            self.assertAlmostEqual(got, want, places=4)
        self.assertAlmostEqual(camera.ortho_height, 50, places=4)
        perspective = _ORTHO_FRONT.replace("OrthographicCamera", "PerspectiveCamera").replace(
            "height 50", "heightAngle 0.78539819")
        self.assertAlmostEqual(cam.Camera.from_dict(ops.camera_from_inventor(perspective, 800, 600)).fov, 45,
                               places=3)
        self.assertIsNone(ops.camera_from_inventor("not a camera", 800, 600))

    def test_named_views_of_an_older_file_read_as_cameras_and_are_carried_over(self):
        exact = {"eye": [5, 5, 5], "target": [0, 0, 0], "up": [0, 0, 1], "projection": "perspective", "fov": 30,
                 "width": 640, "height": 480}
        self.doc.Meta[ops.VIEWS_KEY] = json.dumps({
            "Iso": {"camera": "#Inventor", "style": "Shaded", "hidden": ["A"], "shown": ["B"], "exact": exact},
            "Old front": {"camera": _ORTHO_FRONT, "style": ""},
            "Broken": {"camera": "nonsense"}})
        store = ops.load_store(self.doc)
        self.assertEqual(sorted(store), ["Iso", "Old front"])
        self.assertEqual(store["Iso"]["camera"]["fov"], 30)
        self.assertEqual(store["Iso"]["view"], {"style": "Shaded", "hidden": ["A"], "shown": ["B"]})
        self.assertEqual(store["Old front"]["camera"]["projection"], "orthographic")
        self.assertNotIn("view", store["Old front"])
        self.save("New")
        self.assertEqual(sorted(ops.load_store(self.doc)), ["Iso", "New", "Old front"])
        self.assertIn("Iso", self.doc.Meta[ops.VIEWS_KEY])  # Meta untouched, as for the older cameras

    def test_older_views_beside_an_older_store_are_listed_then_carried_over_once(self):
        """BUG-3218: a file whose store object was made before the views were carried over (a BUG-3070 build)
        still lists its Meta views; the first save writes them into the store, and a delete then sticks."""
        store = self.doc.addObject("App::FeaturePython", ops.STORE_OBJECT)
        store.addProperty("App::PropertyString", ops.STORE_PROPERTY)
        setattr(store, ops.STORE_PROPERTY, json.dumps({"Hero": {"camera": {"eye": [1, 2, 3], "target": [0, 0, 0]}}}))
        self.doc.Meta[ops.VIEWS_KEY] = json.dumps({"Old front": {"camera": _ORTHO_FRONT},
                                                   "Hero": {"camera": _ORTHO_FRONT}})
        listed = ops.load_store(self.doc)
        self.assertEqual(sorted(listed), ["Hero", "Old front"])
        self.assertEqual(listed["Hero"]["camera"]["eye"], [1, 2, 3])  # the store wins over Meta
        self.save("New")
        self.assertEqual(sorted(ops.load_store(self.doc)), ["Hero", "New", "Old front"])
        run(self.doc, ops.delete_camera, "CAD.CAMERA.DELETE", name="Old front")
        self.assertEqual(sorted(ops.load_store(self.doc)), ["Hero", "New"])
        self.assertIn("Old front", self.doc.Meta[ops.VIEWS_KEY])  # Meta untouched

    def test_a_stored_camera_wins_over_an_older_view_of_the_same_name(self):
        self.doc.Meta[ops.STORE_KEY] = '{"Front": {"camera": {"eye": [0, 0, 9], "target": [0, 0, 0]}}}'
        self.doc.Meta[ops.VIEWS_KEY] = json.dumps({"Front": {"camera": _ORTHO_FRONT}})
        self.assertEqual(ops.load_store(self.doc)["Front"]["camera"]["eye"], [0, 0, 9])


class StoreWritesRunInProcessTests(unittest.TestCase):
    def test_camera_store_writes_are_pinned(self):
        # BUG-3218: a worker replica has no document Meta, so a routed first save dropped the older Meta views.
        from foamcad.sched import scheduler  # noqa: PLC0415

        self.assertLessEqual({"CAD.CAMERA.SET", "CAD.CAMERA.DELETE"}, scheduler.CHANGESET_GAPS)


class SolveTests(unittest.TestCase):
    def _photo(self, folder, width=640, height=480):
        path = str(Path(folder) / "p.png")
        Path(path).write_bytes(render.encode_png([[[0, 0, 0]] * width] * height))
        return path

    def test_solve_recovers_the_camera_and_stores_it_with_the_photo(self):
        truth = cam.Camera(eye=(300, -400, 200), target=(0, 0, 20), fov=40, width=640, height=480)
        pts = [(x, y, z) for x in (-50, 60) for y in (-40, 70) for z in (0, 80)]
        pix = [truth.project(p)[:2] for p in pts]
        doc = Doc()
        with tempfile.TemporaryDirectory() as folder:
            out = run(doc, ops.solve_camera, "CAD.CAMERA.SOLVE", name="Photo", points=pts, pixels=pix,
                      photo={"file": self._photo(folder), "opacity": 0.4})
        self.assertLess(out["rms_px"], 0.5)
        self.assertAlmostEqual(out["camera"]["fov"], 40, delta=0.5)
        for got, want in zip(out["camera"]["eye"], truth.eye):
            self.assertAlmostEqual(got, want, delta=2.0)
        self.assertEqual(ops.load_store(doc)["Photo"]["photo"]["opacity"], 0.4)

    def test_bad_correspondences_are_refused_not_stored(self):
        truth = cam.Camera(eye=(300, -400, 200), target=(0, 0, 20), fov=40, width=640, height=480)
        pts = [(x, y, z) for x in (-50, 60) for y in (-40, 70) for z in (0, 80)]
        pix = [truth.project(p)[:2] for p in pts]
        pix[0] = (pix[0][0] + 200, pix[0][1] - 150)
        doc = Doc()
        with self.assertRaisesRegex(GeometryError, "px RMS"):
            run(doc, ops.solve_camera, "CAD.CAMERA.SOLVE", points=pts, pixels=pix, width=640, height=480,
                tolerance=1.0)
        self.assertEqual(ops.load_store(doc), {})

    def test_too_few_points(self):
        with self.assertRaises(GeometryError):
            run(Doc(), ops.solve_camera, "CAD.CAMERA.SOLVE", points=[[0, 0, 0]] * 3,
                pixels=[[1, 1]] * 3, width=640, height=480)


class UnitTests(unittest.TestCase):
    """BUG-2300: the facade sends fov and the lengths as Quantities; the handlers read them in deg / mm."""

    def test_quantities_become_the_camera_units(self):
        from foamcad.facade.envelope import Quantity  # noqa: PLC0415

        out = ops.plain({"fov": Quantity(0.5, "rad"), "focal_length": Quantity(3.5, "cm"),
                         "sensor_height": Quantity(24.0, "mm"), "ortho_height": Quantity(0.1, "m"),
                         "scale": Quantity(2.5, "ratio"), "scale_bar": Quantity(12.5, "mm"),
                         "tolerance": Quantity(0.05, "mm"), "eye": [1, 2, 3]})
        self.assertAlmostEqual(out["fov"], 28.6478897565, places=6)
        self.assertEqual((out["focal_length"], out["sensor_height"], out["ortho_height"]), (35.0, 24.0, 100.0))
        self.assertEqual((out["scale"], out["scale_bar"], out["tolerance"]), (2.5, 12.5, 0.05))
        self.assertEqual(out["eye"], [1, 2, 3])
        self.assertEqual(ops.plain({"tolerance": Quantity(2.5, "ratio")}, tolerance=ops._pixels)["tolerance"], 2.5)
        self.assertEqual(ops.plain({"fov": 30, "scale": 2.5}), {"fov": 30, "scale": 2.5}, "plain numbers as given")

    def test_set_stores_a_quantity_fov_in_degrees(self):
        from foamcad.facade.envelope import Quantity  # noqa: PLC0415

        out = run(Doc(), ops.set_camera, "CAD.CAMERA.SET", name="Q", eye=[100, -200, 50], target=[0, 0, 10],
                  fov=Quantity(37.5, "deg"))
        self.assertEqual(out["camera"]["fov"], 37.5)


if __name__ == "__main__":
    unittest.main()
