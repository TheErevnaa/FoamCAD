# SPDX-License-Identifier: LGPL-2.1-or-later
"""Focused Coin render-state checks for readable Move handles."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

from pivy import coin

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from Gui.manipulator import (  # noqa: E402
    MoveTriadHandle,
    _ROTATION_RING_RADIUS,
    _ROTATION_LABEL_OFFSETS,
    handle_world_scale,
    move_fields_pivot,
    move_handle_pivot,
)


class _Field:
    def __init__(self, value):
        self.value = value

    def getValue(self):
        return self.value


class ManipulatorRenderStateTests(unittest.TestCase):
    def test_exact_position_fields_update_world_pivot_through_parent(self):
        fields = {
            "position_x": (type("Widget", (), {"value": lambda self: 2.0})(), None),
            "position_y": (
                type("Widget", (), {"value": lambda self: 3.0})(),
                type("Units", (), {"currentText": lambda self: "cm"})(),
            ),
            "position_z": (type("Widget", (), {"value": lambda self: -4.0})(), None),
        }

        class Vector:
            def __init__(self, x_value, y_value, z_value):
                self.x, self.y, self.z = x_value, y_value, z_value

        parent = type(
            "Placement",
            (),
            {"multVec": lambda self, value: Vector(value.x + 100, value.y + 20, value.z)},
        )()
        pivot = move_fields_pivot(fields, parent, Vector)
        self.assertEqual((pivot.x, pivot.y, pivot.z), (102.0, 50.0, -4.0))

    def test_move_pivot_uses_global_placement_base_not_shape_center(self):
        pivot = object()
        shape_center = object()
        obj = type(
            "Object",
            (),
            {
                "Shape": type(
                    "Shape", (), {"BoundBox": type("Bounds", (), {"Center": shape_center})()}
                )(),
                "getGlobalPlacement": lambda self: type(
                    "Placement", (), {"Base": pivot}
                )(),
            },
        )()
        self.assertIs(move_handle_pivot(obj), pivot)
        self.assertIsNot(move_handle_pivot(obj), shape_center)

    def test_rotation_label_offsets_are_distinct_and_outside_ring(self):
        self.assertEqual(set(_ROTATION_LABEL_OFFSETS), {"X", "Y", "Z"})
        self.assertEqual(len(set(_ROTATION_LABEL_OFFSETS.values())), 3)
        for x_value, y_value, _z_value in _ROTATION_LABEL_OFFSETS.values():
            self.assertGreater(math.hypot(x_value, y_value), 1.0)

    def test_orthographic_scale_uses_a_readable_view_fraction(self):
        camera = type("Camera", (), {"height": _Field(100.0)})()
        self.assertAlmostEqual(handle_world_scale(camera), 5.2)

    def test_perspective_scale_uses_visible_height_at_focal_plane(self):
        camera = type(
            "Camera",
            (),
            {"heightAngle": _Field(1.0), "focalDistance": _Field(10.0)},
        )()
        expected = 2.0 * 10.0 * math.tan(.5) * .052
        self.assertAlmostEqual(handle_world_scale(camera), expected)

    def test_rotation_parts_are_annulus_faces_with_unpickable_line_feedback(self):
        handle = MoveTriadHandle.__new__(MoveTriadHandle)
        handle.coin = coin
        dragger = coin.SoRotateDiscDragger()
        handle._configure_rotation_dragger(dragger, (.92, .18, .16))
        rotator = dragger.getPart("rotator", False)
        active = dragger.getPart("rotatorActive", False)
        feedback = dragger.getPart("feedback", False)

        self.assertTrue(rotator.getChild(4).isOfType(
            coin.SoIndexedFaceSet.getClassTypeId()
        ))
        self.assertTrue(active.getChild(4).isOfType(
            coin.SoIndexedFaceSet.getClassTypeId()
        ))
        self.assertEqual(
            rotator.getChild(0).style.getValue(), coin.SoPickStyle.SHAPE_ON_TOP
        )
        self.assertEqual(
            feedback.getChild(0).style.getValue(), coin.SoPickStyle.UNPICKABLE
        )
        material = feedback.getChild(1)
        draw = feedback.getChild(2)
        self.assertAlmostEqual(float(draw.lineWidth.getValue()), 3.0)
        self.assertEqual(draw.style.getValue(), coin.SoDrawStyle.LINES)
        self.assertTrue(material.isOverride())
        self.assertAlmostEqual(float(material.transparency.getValues()[0]), 0.0)
        ring = feedback.getChild(4)
        self.assertTrue(ring.isOfType(coin.SoLineSet.getClassTypeId()))
        self.assertEqual(ring.numVertices.getValues()[0], 73)
        color = material.diffuseColor.getValues()[0]
        self.assertAlmostEqual(float(color[0]), .92, places=5)
        self.assertAlmostEqual(float(color[1]), .18, places=5)
        self.assertAlmostEqual(float(color[2]), .16, places=5)

    def test_ray_pick_hits_ring_edge_and_misses_center(self):
        handle = MoveTriadHandle.__new__(MoveTriadHandle)
        handle.coin = coin
        annulus = handle._ring_annulus_part((.20, .42, .95))
        viewport = coin.SbViewportRegion(256, 256)

        edge_pick = coin.SoRayPickAction(viewport)
        edge_pick.setRay(
            coin.SbVec3f(_ROTATION_RING_RADIUS, 0.0, 5.0),
            coin.SbVec3f(0.0, 0.0, -1.0),
        )
        edge_pick.apply(annulus)
        self.assertIsNotNone(edge_pick.getPickedPoint())

        center_pick = coin.SoRayPickAction(viewport)
        center_pick.setRay(
            coin.SbVec3f(0.0, 0.0, 5.0), coin.SbVec3f(0.0, 0.0, -1.0)
        )
        center_pick.apply(annulus)
        self.assertIsNone(center_pick.getPickedPoint())

    def test_translation_arrow_remains_reachable_inside_rotation_ring(self):
        handle = MoveTriadHandle.__new__(MoveTriadHandle)
        handle.coin = coin
        scene = coin.SoSeparator()
        scene.addChild(handle._ring_annulus_part((.92, .18, .16)))
        arrow = coin.SoTranslate1Dragger()
        scene.addChild(arrow)
        pick = coin.SoRayPickAction(coin.SbViewportRegion(256, 256))
        pick.setRay(
            coin.SbVec3f(.5, 0.0, 5.0), coin.SbVec3f(0.0, 0.0, -1.0)
        )
        pick.apply(scene)
        point = pick.getPickedPoint()
        self.assertIsNotNone(point)
        self.assertGreaterEqual(point.getPath().findNode(arrow), 0)

    def test_offscreen_render_is_a_visible_ring_not_a_filled_disc(self):
        handle = MoveTriadHandle.__new__(MoveTriadHandle)
        handle.coin = coin
        root = coin.SoSeparator()
        camera = coin.SoOrthographicCamera()
        camera.position = (0.0, 0.0, 5.0)
        camera.height = 4.0
        root.addChild(camera)

        preview = coin.SoSeparator()
        preview_material = coin.SoMaterial()
        preview_material.diffuseColor = (.1, .4, 1.0)
        preview_material.transparency = .45
        preview.addChild(preview_material)
        preview_shape = coin.SoCube()
        preview_shape.width = 2.4
        preview_shape.height = 2.4
        preview_shape.depth = .2
        preview.addChild(preview_shape)
        root.addChild(preview)

        overlay, _pick = handle._overlay_group()
        overlay.addChild(handle._ring_annulus_part((1.0, 0.0, 0.0)))
        root.addChild(overlay)
        renderer = coin.SoOffscreenRenderer(coin.SbViewportRegion(256, 256))
        self.assertTrue(renderer.render(root))
        pixels = bytes(renderer.getBuffer())
        red_pixels = sum(
            1
            for index in range(0, len(pixels), 3)
            if pixels[index] > 100
            and pixels[index] > pixels[index + 1] * 2
            and pixels[index] > pixels[index + 2] * 2
        )
        center = (128 * 256 + 128) * 3
        self.assertGreater(red_pixels, 500)
        self.assertLess(red_pixels, 12000)
        self.assertLess(pixels[center], 100)


if __name__ == "__main__":
    unittest.main()
