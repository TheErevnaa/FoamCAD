# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1010: SpaceMouse backend choice, motion model and fallback, driven by a simulated device.

No 3Dconnexion hardware or 3DxWare is needed: `SimulatedDevice` produces the 6-axis samples a cap would,
the pure `Gui.spacemouse` module turns them into pan / zoom / orbit steps, and a recording view stands in for
the 3D view. `spacemouse_gui_check.py` runs the same stream against a live view and reads the camera back;
what only a real cap can show (its feel, 3DxWare's profile) stays on the checklist in SPACEMOUSE.md.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import spacemouse as sm  # noqa: E402


class RecordingView:
    def __init__(self):
        self.calls = []

    def pan(self, dx, dy):
        self.calls.append(("pan", dx, dy))

    def zoom(self, factor):
        self.calls.append(("zoom", factor))

    def orbit(self, rx, ry, rz):
        self.calls.append(("orbit", rx, ry, rz))


class Backend(unittest.TestCase):
    def test_current_driver_uses_navlib(self):
        pick = sm.choose_backend(navlib_found=True, legacy_requested=False, device_ids=[(0x256F, 0xC635)])
        self.assertEqual(pick.backend, "navlib")
        self.assertFalse(pick.change_preference)

    def test_legacy_switch_wins(self):
        pick = sm.choose_backend(navlib_found=True, legacy_requested=True, device_ids=[])
        self.assertEqual(pick.backend, "legacy")

    def test_device_without_driver_falls_back_to_legacy_and_asks_for_the_switch(self):
        pick = sm.choose_backend(navlib_found=False, legacy_requested=False, device_ids=[(0x046D, 0xC626)])
        self.assertEqual(pick.backend, "legacy")
        self.assertTrue(pick.change_preference)
        self.assertIn("restart", pick.advice.lower())

    def test_neither_driver_nor_device_is_none_with_advice(self):
        pick = sm.choose_backend(navlib_found=False, legacy_requested=False, device_ids=[])
        self.assertEqual(pick.backend, "none")
        self.assertFalse(pick.change_preference)
        self.assertIn("3DxWare", pick.advice)

    def test_only_3dconnexion_vendor_ids_count(self):
        self.assertTrue(sm.is_spacemouse(0x046D, 0xC626))      # Logitech-era 3Dconnexion
        self.assertTrue(sm.is_spacemouse(0x256F, 0xC635))      # 3Dconnexion
        self.assertFalse(sm.is_spacemouse(0x046D, 0xC52B))     # a Logitech receiver
        self.assertFalse(sm.is_spacemouse(0x1234, 0xC626))

    def test_hid_scan_finds_devices_in_registry_style_names(self):
        names = ["HID\\VID_256F&PID_C635\\6&1&0&0000", "HID\\VID_046D&PID_C52B\\7&2", "HID\\NOTANID", "HID\\VID_ZZZZ&PID_0001\\1"]
        self.assertEqual(sm.devices_from_hid_names(names), [(0x256F, 0xC635)])

    def test_apply_writes_the_preference_once_and_reports(self):
        store = {}
        pick = sm.choose_backend(navlib_found=False, legacy_requested=False, device_ids=[(0x256F, 0xC635)])
        self.assertTrue(sm.apply_choice(pick, lambda key, value: store.__setitem__(key, value)))
        self.assertEqual(store, {"LegacySpaceMouseDevices": True})
        store.clear()
        self.assertFalse(sm.apply_choice(sm.choose_backend(True, False, []), lambda *a: store.update({a[0]: a[1]})))
        self.assertEqual(store, {})


class MotionModel(unittest.TestCase):
    def setUp(self):
        self.model = sm.MotionModel()
        self.view = RecordingView()

    def run_samples(self, samples, dt=0.016):
        for s in samples:
            self.model.step(s, dt, self.view)

    def test_rest_and_noise_inside_the_dead_zone_do_nothing(self):
        dev = sm.SimulatedDevice()
        self.run_samples(dev.rest(10) + dev.noise(10, amplitude=sm.DEAD_ZONE - 1))
        self.assertEqual(self.view.calls, [])

    def test_push_pans_and_the_motion_stops_with_the_cap(self):
        dev = sm.SimulatedDevice()
        self.run_samples(dev.push(tx=300, frames=5) + dev.rest(3))
        pans = [c for c in self.view.calls if c[0] == "pan"]
        self.assertEqual(len(pans), 5)
        self.assertGreater(pans[0][1], 0)
        self.assertEqual(len(self.view.calls), 5)

    def test_pull_back_zooms_out_push_down_zooms_in(self):
        dev = sm.SimulatedDevice()
        self.run_samples(dev.push(tz=300, frames=1))
        self.run_samples(dev.push(tz=-300, frames=1))
        zooms = [c[1] for c in self.view.calls if c[0] == "zoom"]
        self.assertEqual(len(zooms), 2)
        self.assertGreater(zooms[0], 1.0)
        self.assertLess(zooms[1], 1.0)

    def test_twist_and_tilt_orbit(self):
        dev = sm.SimulatedDevice()
        self.run_samples(dev.push(rx=250, ry=0, rz=0, frames=2))
        orbits = [c for c in self.view.calls if c[0] == "orbit"]
        self.assertEqual(len(orbits), 2)
        self.assertNotEqual(orbits[0][1], 0.0)

    def test_dominant_axis_suppresses_cross_talk(self):
        model = sm.MotionModel(dominant=True)
        model.step(sm.Sample(tx=400, ty=60, tz=0, rx=0, ry=0, rz=0), 0.016, self.view)
        pan = self.view.calls[0]
        self.assertEqual(pan[2], 0.0)
        self.assertGreater(pan[1], 0)

    def test_motion_scales_with_sensitivity_and_time(self):
        slow, fast = RecordingView(), RecordingView()
        sample = sm.Sample(tx=300, ty=0, tz=0, rx=0, ry=0, rz=0)
        sm.MotionModel(sensitivity=1.0).step(sample, 0.016, slow)
        sm.MotionModel(sensitivity=2.0).step(sample, 0.016, fast)
        self.assertAlmostEqual(fast.calls[0][1], 2 * slow.calls[0][1])
        double = RecordingView()
        sm.MotionModel(sensitivity=1.0).step(sample, 0.032, double)
        self.assertAlmostEqual(double.calls[0][1], 2 * slow.calls[0][1])

    def test_a_glitch_sample_is_dropped(self):
        self.model.step(sm.Sample(tx=sm.GLITCH_LIMIT + 1, ty=0, tz=0, rx=0, ry=0, rz=0), 0.016, self.view)
        self.assertEqual(self.view.calls, [])
        self.assertEqual(self.model.dropped, 1)

    def test_a_stalled_stream_stops_the_motion(self):
        """A cap pushed, then the device vanishes (unplugged, driver restart): the view must not keep moving."""
        dev = sm.SimulatedDevice()
        self.run_samples(dev.push(tx=300, frames=3))
        n = len(self.view.calls)
        self.model.tick_without_sample(sm.STALL_SECONDS + 0.01, self.view)
        self.model.tick_without_sample(0.016, self.view)
        self.assertEqual(len(self.view.calls), n)
        self.assertTrue(self.model.stalled)
        self.run_samples(dev.push(tx=300, frames=1))
        self.assertFalse(self.model.stalled)
        self.assertEqual(len(self.view.calls), n + 1)

    def test_a_view_that_raises_does_not_break_the_stream(self):
        class Broken(RecordingView):
            def pan(self, dx, dy):
                raise RuntimeError("view closed")

        view = Broken()
        self.model.step(sm.Sample(tx=300, ty=0, tz=0, rx=0, ry=0, rz=0), 0.016, view)
        self.model.step(sm.Sample(tx=0, ty=0, tz=300, rx=0, ry=0, rz=0), 0.016, view)
        self.assertEqual([c[0] for c in view.calls], ["zoom"])
        self.assertEqual(self.model.errors, 1)


class Diagnostics(unittest.TestCase):
    def test_report_lists_every_fact_and_the_gap(self):
        report = sm.diagnose(navlib_found=False, legacy_requested=False, device_ids=[], dll_has_support=True)
        text = sm.format_report(report)
        for needle in ("3DxWare", "NavLib", "legacy", "no 3D mouse"):
            self.assertIn(needle.lower(), text.lower())
        self.assertEqual(report["backend"], "none")


class SimulatedDeviceTests(unittest.TestCase):
    def test_streams_have_the_requested_length_and_axes(self):
        dev = sm.SimulatedDevice()
        self.assertEqual(len(dev.push(tx=100, frames=7)), 7)
        self.assertTrue(all(s.tx == 100 and s.ty == 0 for s in dev.push(tx=100, frames=2)))
        self.assertTrue(all(s.is_rest() for s in dev.rest(3)))


class _Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __add__(self, o):
        return _Vec(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o):
        return _Vec(self.x - o.x, self.y - o.y, self.z - o.z)

    def __mul__(self, k):
        return _Vec(self.x * k, self.y * k, self.z * k)


class _Rot:
    """A quaternion (x, y, z, w), as the application's Rotation keeps it in ``Q``."""

    def __init__(self, axis=None, degrees=0.0, q=None):
        import math
        if q is None:
            n = math.sqrt(axis.x ** 2 + axis.y ** 2 + axis.z ** 2) or 1.0
            s, c = math.sin(math.radians(degrees) / 2), math.cos(math.radians(degrees) / 2)
            q = (axis.x / n * s, axis.y / n * s, axis.z / n * s, c)
        self.Q = tuple(q)

    def __mul__(self, o):
        x1, y1, z1, w1 = self.Q
        x2, y2, z2, w2 = o.Q
        return _Rot(q=(w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2, w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
                       w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2, w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2))

    def multVec(self, v):
        x, y, z, w = self.Q
        p = self * _Rot(q=(v.x, v.y, v.z, 0.0)) * _Rot(q=(-x, -y, -z, w))
        return _Vec(*p.Q[:3])


class _Field:
    def __init__(self, *value):
        self.value = value

    def setValue(self, *value):
        self.value = value

    def getValue(self):
        field = self

        class _Got:
            def getValue(self):
                return field.value
        return _Got() if len(self.value) == 3 else self.value[0]


class _AnimatedView:
    """A view whose setCameraOrientation only starts a navigation animation (the default), as the live one does."""

    def __init__(self):
        self.node = type("Camera", (), {})()
        self.node.position = _Field(0.0, 0.0, 10.0)
        self.node.focalDistance = _Field(10.0)
        self.node.orientation = _Field(0.0, 0.0, 0.0, 1.0)
        self.animations = 0

    def getCameraNode(self):
        return self.node

    def getCameraOrientation(self):
        return _Rot(q=self.node.orientation.value)

    def setCameraOrientation(self, rotation, *_args):
        self.animations += 1  # the camera itself does not turn in this call


class OrbitTurnsTheCamera(unittest.TestCase):
    """P24-W6C3 (sv_spacemouse): a held tilt turned 0 deg because orbit went through the animated setter."""

    def test_orbit_turns_the_camera_node_and_keeps_the_pivot(self):
        import math
        import types
        fake = types.SimpleNamespace(Vector=_Vec, Rotation=_Rot)
        saved = sys.modules.get("FoamApp")
        sys.modules["FoamApp"] = fake
        try:
            view = _AnimatedView()
            coin = sm.CoinView(view)
            for _ in range(10):
                coin.orbit(math.radians(3), 0.0, 0.0)
        finally:
            if saved is None:
                sys.modules.pop("FoamApp", None)
            else:
                sys.modules["FoamApp"] = saved
        x, y, z, w = view.node.orientation.value
        self.assertAlmostEqual(math.degrees(2 * math.acos(min(1.0, abs(w)))), 30.0, places=3)
        self.assertEqual(view.animations, 0)
        back = view.getCameraOrientation().multVec(_Vec(0, 0, 1))
        px, py, pz = view.node.position.value
        pivot = (px - back.x * 10.0, py - back.y * 10.0, pz - back.z * 10.0)
        self.assertLess(math.dist(pivot, (0.0, 0.0, 0.0)), 1e-6)


if __name__ == "__main__":
    unittest.main()
