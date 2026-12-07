"""Native Coin smoke checks for the Move triad's node lifecycle."""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == "__main__":
    for name in tuple(sys.modules):
        if name == "foamcad" or name.startswith("foamcad."):
            del sys.modules[name]

from pivy import coin  # noqa: E402
from Gui.manipulator import MoveTriadHandle, move_handle_pivot  # noqa: E402


@unittest.skipIf(FoamApp is None, native_reason())
class NativeMoveTriadTests(unittest.TestCase):
    def test_display_pivot_matches_nested_objects_global_placement_origin(self):
        document = FoamApp.newDocument("MovePivotTest")
        try:
            container = document.addObject("App::Part", "Container")
            body = document.addObject("Part::Box", "Body")
            container.addObject(body)
            container.Placement.Base = FoamApp.Vector(100, 20, 0)
            body.Placement.Base = FoamApp.Vector(12, -4, 3)
            document.recompute()

            pivot = move_handle_pivot(body)
            expected = body.getGlobalPlacement().Base
            self.assertAlmostEqual(pivot.x, expected.x)
            self.assertAlmostEqual(pivot.y, expected.y)
            self.assertAlmostEqual(pivot.z, expected.z)
            self.assertAlmostEqual(pivot.x, 112.0)
            self.assertAlmostEqual(pivot.y, 16.0)
            self.assertAlmostEqual(pivot.z, 3.0)
            self.assertNotAlmostEqual(pivot.x, body.Shape.BoundBox.Center.x)
        finally:
            FoamApp.closeDocument(document.Name)

    def test_native_rotation_dragger_drives_exact_field_and_preview_callback(self):
        class Widget:
            def __init__(self):
                self.current = 10.0

            def value(self):
                return self.current

            def setValue(self, value):
                self.current = value

            def minimum(self):
                return -1000.0

            def maximum(self):
                return 1000.0

        class Axis:
            def __init__(self):
                self.current = "Z"

            def setCurrentText(self, value):
                self.current = value

        dragger = coin.SoRotateDiscDragger()
        widget = Widget()
        axis = Axis()
        previews = []
        handle = MoveTriadHandle.__new__(MoveTriadHandle)
        handle.coin = coin
        handle.closed = False
        handle.moving = False
        handle.draggers = {dragger: "rotation"}
        handle.rotation_draggers = {dragger}
        handle.dragger_axes = {dragger: "Y"}
        handle.fields = {"rotation": (widget, None)}
        handle.axis_widget = axis
        handle.dock = types.SimpleNamespace(_foamcad_request_preview=lambda: previews.append(True))

        MoveTriadHandle.start(handle, dragger)
        dragger.rotation.setValue(coin.SbRotation(coin.SbVec3f(0, 0, 1), 0.5))
        MoveTriadHandle.finish(handle, dragger)

        self.assertEqual(axis.current, "Y")
        # BUG-3558 (2177e813e8): the triad's drags step like every other handle's: 38.647889 deg rounds to 39
        self.assertAlmostEqual(widget.current, 39.0, places=5)
        self.assertEqual(previews, [True])

    def test_native_draggers_can_be_hidden_without_disabling_coin_nodes(self):
        handle = MoveTriadHandle.__new__(MoveTriadHandle)
        handle.coin = coin
        handle.pick_styles = {name: coin.SoPickStyle() for name in ("position_x", "position_y", "position_z")}
        handle.rotation_pick_styles = [coin.SoPickStyle() for _ in range(3)]
        for pick in handle.pick_styles.values():
            pick.style = coin.SoPickStyle.SHAPE
        handle.set_available("position_y", False)
        self.assertEqual(handle.pick_styles["position_y"].style.getValue(), coin.SoPickStyle.UNPICKABLE)
        self.assertEqual(handle.pick_styles["position_x"].style.getValue(), coin.SoPickStyle.SHAPE)
        handle.set_available("position_y", True)  # shown again it is picked over the body (SHAPE_ON_TOP)
        self.assertEqual(handle.pick_styles["position_y"].style.getValue(), coin.SoPickStyle.SHAPE_ON_TOP)

    def test_rotation_rings_use_native_rotation_and_material_parts(self):
        handle = MoveTriadHandle.__new__(MoveTriadHandle)
        handle.coin = coin
        dragger = coin.SoRotateDiscDragger()
        handle._color_dragger(dragger, (0.92, 0.18, 0.16))
        dragger.rotation.setValue(coin.SbRotation(coin.SbVec3f(0, 0, 1), 0.5))
        handle.rotation_draggers = {dragger}

        self.assertAlmostEqual(handle._amount(dragger), 28.647889, places=5)
        material = dragger.getPart("rotator", False).getChild(0)
        color = material.diffuseColor.getValues()[0]
        self.assertAlmostEqual(float(color[0]), 0.92, places=5)
        self.assertFalse(hasattr(dragger, "enabled"))

    def test_native_dragger_has_translation_field(self):
        handle = MoveTriadHandle.__new__(MoveTriadHandle)
        handle.coin = coin
        dragger = coin.SoTranslate1Dragger()
        handle._color_dragger(dragger, (0.20, 0.42, 0.95))
        dragger.translation = (2.0, 0.0, 0.0)
        self.assertAlmostEqual(float(dragger.translation.getValue()[0]), 2.0)
        material = dragger.getPart("translator", False).getChild(0)
        color = material.diffuseColor.getValues()[0]
        self.assertAlmostEqual(float(color[2]), 0.95, places=5)


if __name__ == "__main__":
    unittest.main()
