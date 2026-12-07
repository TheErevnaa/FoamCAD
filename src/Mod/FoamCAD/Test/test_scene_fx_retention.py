# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4455 / BUG-1742: per-view scene display objects must not outlive their 3D view.

pivy keeps a sensor's callback for the life of the process, so the gizmo hook and the navigation watcher of every
closed view (with the document's gizmo layer, its Coin nodes and images, and a QTimer) stayed alive; and the gizmo
layer and the shadow / AO mirrors never dropped the Coin refs they took. Plain CPython with pivy (skipped without)."""
import gc
import sys
import types
import unittest
import weakref
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from _module_stubs import patch_modules
except ImportError:
    from Test._module_stubs import patch_modules

try:
    from pivy import coin
except Exception:  # noqa: BLE001 - no pivy in this interpreter
    coin = None


def _pyside_shim():
    """navigation imports FoamCAD's ``PySide`` shim; plain CPython has only PySide6. The modules to patch in, or None."""
    if "PySide" in sys.modules:
        return {}
    try:
        from PySide6 import QtCore
    except Exception:  # noqa: BLE001
        return None
    shim = types.ModuleType("PySide")
    shim.QtCore = QtCore
    return {"PySide": shim}


@unittest.skipIf(coin is None, "pivy is not importable here")
class WeakSensorTests(unittest.TestCase):
    def test_pivy_still_pins_a_bound_method(self):
        """The pivy behaviour the fix works around (if this starts failing, pivy was fixed)."""
        class Holder:
            def __init__(self):
                self.sensor = coin.SoNodeSensor(self.cb, None)

            def cb(self, _data, _sensor):
                pass

        ref = weakref.ref(Holder())
        gc.collect()
        self.assertIsNotNone(ref())

    def test_weak_sensor_calls_back_and_lets_its_owner_go(self):
        from Gui.scene_fx import nodes

        class Owner:
            def __init__(self):
                self.hits = []
                self.sensor = nodes.weak_sensor("SoNodeSensor", self.moved, coin)

            def moved(self, data, sensor):
                self.hits.append((data, sensor))

        camera = coin.SoPerspectiveCamera()
        camera.ref()
        try:
            owner = Owner()
            owner.sensor.setPriority(0)
            owner.sensor.attach(camera)
            camera.heightAngle.setValue(0.3)
            coin.SoDB.getSensorManager().processImmediateQueue()
            self.assertEqual(len(owner.hits), 1)
            self.assertIsNone(owner.hits[0][0])
            owner.sensor.detach()
            owner.hits.clear()
            ref = weakref.ref(owner)
            del owner
            gc.collect()
            self.assertIsNone(ref())
        finally:
            camera.unref()

    def test_what_pivy_keeps_per_sensor_is_small(self):
        """The fix-arm soak on ERE-3 still showed +180 WeakMethod, function and 2 x 180 cells for 180 sensors: pivy
        keeps the data object, so it is one plain weak reference now (with pivy's own tuple, at most 2 a sensor)."""
        from Gui.scene_fx import nodes

        class Owner:
            def __init__(self):
                self.sensor = nodes.weak_sensor("SoNodeSensor", self.moved, coin)

            def moved(self, _data, _sensor):
                pass

        # A first batch takes the one-time costs (the shared callback, pivy's and the interpreter's caches: 15 to 20
        # objects, which made the full suite land on exactly 420 for 200 sensors); the second batch is what each
        # sensor keeps, measured 2.0 a sensor (one weak reference, one pivy tuple). The measured batch is 1000 sensors,
        # so objects other suite threads make meanwhile (421 for 200 in the merge-35 full run) stay inside a 100 slack
        # while a third object a sensor (+1000) still fails.
        for _ in range(200):
            Owner()
        gc.collect()
        before = len(gc.get_objects())
        for _ in range(1000):
            Owner()
        gc.collect()
        self.assertLess(len(gc.get_objects()) - before, 2 * 1000 + 100)

    def test_navigation_watcher_is_freed(self):
        shim = _pyside_shim()
        if shim is None:
            self.skipTest("PySide6 is not importable here")
        with patch_modules(shim):
            self._navigation_watcher_is_freed()

    def _navigation_watcher_is_freed(self):
        from Gui.scene_fx import navigation

        state = navigation._ViewState()
        camera = coin.SoOrthographicCamera()
        camera.ref()
        try:
            state.watch(camera)
            state.release()
            ref = weakref.ref(state)
            del state
            gc.collect()
            self.assertIsNone(ref())
        finally:
            camera.unref()


@unittest.skipIf(coin is None, "pivy is not importable here")
class ReleaseUnrefTests(unittest.TestCase):
    def test_mirrors_release_drops_their_refs(self):
        from Gui.scene_fx import rig

        mirrors = rig._Mirrors()
        nodes = (mirrors.casters, mirrors.caster_scene, mirrors.ao)
        for node in nodes:
            node.ref()  # the test's own ref keeps the node readable after release
        held_by_wrapper = coin.SoGroup().getRefCount()  # what pivy's own wrapper holds
        mirrors.release()
        try:  # after release only the wrapper and the test hold them: no parent, no ref left from __init__
            self.assertEqual([node.getRefCount() for node in nodes], [held_by_wrapper + 1] * 3)
        finally:
            for node in nodes:
                node.unref()

    def test_gizmo_layer_release_drops_the_root_ref_once(self):
        from Gui.scene_fx import gizmo

        layer = gizmo.GizmoLayer(display=None)
        root = layer.root
        root.ref()
        try:
            before = root.getRefCount()
            layer.release()
            self.assertEqual(root.getRefCount(), before - 1)
            layer.release()
            self.assertEqual(root.getRefCount(), before - 1)
            self.assertEqual(layer.gizmos, {})
        finally:
            root.unref()


class SensorSitesTests(unittest.TestCase):
    def test_per_view_sensors_hold_no_bound_method(self):
        root = Path(__file__).resolve().parents[1] / "Gui" / "scene_fx"
        for name in ("gizmo.py", "navigation.py"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("SoNodeSensor(self", text, name)
            self.assertNotIn("SoNodeSensor(lambda", text, name)
            self.assertIn("weak_sensor(", text, name)


if __name__ == "__main__":
    unittest.main()
