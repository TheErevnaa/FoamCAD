# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 M4 (M4P-C): the pure parts of the bounding-box preview used while the camera moves."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))


def _module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("interaction_lod_under_test", MODULE / "Gui" / "interaction_lod.py")
    mod = importlib.util.module_from_spec(spec)
    import types  # BUG-2459: loaded by file path, so the module's flat `from i18n import tr` needs a stub
    from unittest.mock import patch

    with patch_modules({"i18n": types.SimpleNamespace(tr=lambda text, context="FoamCAD": text)}):
        spec.loader.exec_module(mod)
    return mod


class BoxVerticesTest(unittest.TestCase):
    def test_24_vertices_with_outward_normals(self):
        lod = _module()
        bounds = (1.0, 2.0, 3.0, 5.0, 8.0, 13.0)
        points, normals = lod.box_vertices(bounds)
        self.assertEqual((len(points), len(normals)), (24, 24))
        centre = (3.0, 5.0, 8.0)
        for quad in range(6):
            quad_points = points[quad * 4:quad * 4 + 4]
            normal = normals[quad * 4]
            self.assertTrue(all(n == normal for n in normals[quad * 4:quad * 4 + 4]))
            # the face lies on the box surface, on the side the normal points to
            axis = [i for i, c in enumerate(normal) if c][0]
            side = bounds[axis + 3] if normal[axis] > 0 else bounds[axis]
            self.assertTrue(all(abs(p[axis] - side) < 1e-12 for p in quad_points))
            # counter-clockwise seen from outside: (p1 - p0) x (p2 - p1) points along the normal
            a, b, c = quad_points[0], quad_points[1], quad_points[2]
            u = tuple(b[i] - a[i] for i in range(3))
            v = tuple(c[i] - b[i] for i in range(3))
            cross = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
            self.assertGreater(sum(cross[i] * normal[i] for i in range(3)), 0)
        self.assertTrue(all(bounds[i] <= p[i] <= bounds[i + 3] for p in points for i in range(3)))
        self.assertEqual({tuple(p) for p in points}, {(x, y, z) for x in (1.0, 5.0) for y in (2.0, 8.0) for z in (3.0, 13.0)})
        self.assertEqual(centre, tuple((bounds[i] + bounds[i + 3]) / 2 for i in range(3)))


class _Obj:
    def __init__(self, type_id, visible=True, shape=True, group=False, flat=False):
        self.TypeId, self.Visibility, self._flat = type_id, visible, flat
        if shape:
            self.Shape = object()
        if group:
            self.Group = []

    def isDerivedFrom(self, name):
        return self._flat and name == "Part::Part2DObject"


class _Doc:
    def __init__(self, objects):
        self.Objects = objects


class OptInTest(unittest.TestCase):
    def test_default_is_off_everywhere(self):
        lod = _module()
        self.assertFalse(lod.DEFAULT_ENABLED)
        text = (MODULE / "Gui" / "interaction_lod.py").read_text(encoding="utf-8")
        self.assertIn('GetBool("FastOrbit", DEFAULT_ENABLED)', text)
        page = (MODULE / "Gui" / "preferences_page.py").read_text(encoding="utf-8")
        row = [line for line in page.splitlines() if '"FastOrbit"' in line][0]
        self.assertIn("bool, False", row)

    def test_attach_needs_opt_in_and_enough_bodies(self):
        lod = _module()
        self.assertFalse(lod.should_attach(False, 5000, 1000))
        self.assertFalse(lod.should_attach(True, 999, 1000))
        self.assertTrue(lod.should_attach(True, 1000, 1000))
        self.assertFalse(lod.should_attach(True, 0, 0))

    def test_blocked_during_edit_dialog_or_tool(self):
        lod = _module()
        self.assertEqual(lod.blocked_reason(), "")
        self.assertTrue(lod.blocked_reason(in_edit=True))
        self.assertTrue(lod.blocked_reason(dialog=True))
        self.assertTrue(lod.blocked_reason(tool=True))

    def test_bodies_are_counted_not_objects(self):
        from foamcad.cad.body_bounds import visible_bodies

        objects = [_Obj("Part::Feature")] * 3 + [
            _Obj("Part::Feature", visible=False), _Obj("App::Link", shape=False),
            _Obj("Sketcher::SketchObject", flat=True), _Obj("Part::Plane", flat=True),
            _Obj("PartDesign::Plane"), _Obj("Part::DatumPlane"), _Obj("App::Part", group=True),
            _Obj("App::Origin", shape=False), _Obj("App::Plane", shape=False)]
        objects[-3] = _Obj("Part::DatumPlane")
        self.assertEqual(len(visible_bodies(_Doc(objects))), 3 + 1)  # 3 solids and 1 link


class CurrentBlockTest(unittest.TestCase):
    """current_block() against a fake FoamGui: edit mode and task dialogs block, nothing open does not."""

    def _run(self, in_edit, dialog):
        import types

        lod = _module()
        gui = types.ModuleType("FoamGui")
        gui.getDocument = lambda _name: types.SimpleNamespace(getInEdit=lambda: object() if in_edit else None)
        gui.Control = types.SimpleNamespace(activeDialog=lambda: dialog)
        saved = sys.modules.get("FoamGui")
        sys.modules["FoamGui"] = gui
        try:
            return lod.current_block("Doc")
        finally:
            if saved is None:
                del sys.modules["FoamGui"]
            else:
                sys.modules["FoamGui"] = saved

    def test_edit_dialog_and_idle(self):
        self.assertEqual(self._run(False, False), "")
        self.assertTrue(self._run(True, False))
        self.assertTrue(self._run(False, True))


class RestoreRulesTest(unittest.TestCase):
    def test_every_camera_path_ends_in_a_settle(self):
        text = (MODULE / "Gui" / "interaction_lod.py").read_text(encoding="utf-8")
        # the render pass is the single trigger (NaviCube, wheel, spacemouse all just move the camera) and only a
        # camera change restarts the settle timer, so a steady stream of other redraws cannot keep the boxes up
        self.assertEqual(text.count("self.timer.start()"), 1)
        self.assertIn("watchdog", text)
        self.assertIn("self.timer.timeout.connect(self._settle)", text)


class RebuildAfterChangeTest(unittest.TestCase):
    """BUG-2605: a document change (the sketch m4pc_lod adds and edits) keeps the view's state and rebuilds its
    boxes on the next quiet tick, so they engage again; nothing is detached or attached afresh."""

    def test_state_survives_a_change_and_rebuilds(self):
        import types
        from unittest import mock

        lod = _module()
        doc = types.SimpleNamespace(Name="Big")
        view = types.SimpleNamespace(getSceneGraph=lambda: object())
        app = types.ModuleType("FoamApp")
        app.ActiveDocument = doc
        app.listDocuments = lambda: {"Big": doc}
        gui = types.ModuleType("FoamGui")
        gui.activeView = lambda: view
        built = []

        def start_build(state, document):
            built.append(document)
            state.build_for = lod._DIRTY.get(state.document_name, 0)
            state.ready_for, state.count = state.build_for, 12  # the build finished at once

        with patch_modules({"FoamApp": app, "FoamGui": gui}), \
                mock.patch.object(lod, "settings", return_value=(True, 1)), \
                mock.patch.object(lod, "_body_count", return_value=12), \
                mock.patch.object(lod, "pump", lambda _state: None), \
                mock.patch.object(lod._ds, "_install", lambda: None), \
                mock.patch.object(lod.ViewLod, "attach", lambda _self: True), \
                mock.patch.object(lod.ViewLod, "start_build", start_build):
            for _ in range(2):  # attach, then a quiet tick builds
                lod._tick()
            state = lod.state_for_active_view()
            self.assertIsNotNone(state)
            self.assertTrue(state._boxes_current())
            observer = lod._Observer()
            observer.slotCreatedObject(types.SimpleNamespace(Document=doc))  # the sketch is added
            observer.slotChangedObject(types.SimpleNamespace(Document=doc), "Geometry")  # and edited
            self.assertFalse(state._boxes_current())
            for _ in range(2):  # the change is seen, then the quiet tick rebuilds
                lod._tick()
            self.assertIs(lod.state_for_active_view(), state)
            self.assertTrue(state._boxes_current())
            self.assertEqual(built, [doc, doc])


class SourceRulesTest(unittest.TestCase):
    def test_gui_only_and_no_model_mutation(self):
        text = (MODULE / "Gui" / "interaction_lod.py").read_text(encoding="utf-8")
        self.assertNotIn("foamcad.facade", text)
        self.assertNotIn("openTransaction", text)
        self.assertIn("SoSwitchElement", text)  # picking keeps seeing the real scene


if __name__ == "__main__":
    unittest.main()
