# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 1-J: framing on open and import (BUG-2760, 2816, 2894, 2895, 2896), pure logic (no Qt, no kernel).

The rule is L7 R-001: an opened document is fitted when nothing framed its camera, or when the restored camera shows
under half of the visible model and does not look at it; an import and a new document's first solid are always
framed; every framing waits until the display meshes are drawn; showing a fully hidden document is not an edit.
"""
import os
import sys
import types
import unittest
from unittest.mock import Mock

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

try:
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
from Gui import native_calls as N  # noqa: E402
from Gui import onboarding  # noqa: E402
from Gui import open_router  # noqa: E402

# What the audit's savedcam fixture (F1d) measured: a 100 mm box seen from the top, 30 mm high, aimed at (90, 90).
F1D = {"unframed": False, "shown": 0.24, "aimed": True}


class Rule(unittest.TestCase):
    def test_grid_is_125_points_spanning_the_box(self):
        pts = N.grid_points((0, 0, 0, 10, 20, 30))
        self.assertEqual(len(pts), 125)
        self.assertIn((0, 0, 0), pts)
        self.assertIn((10, 20, 30), pts)
        self.assertIn((5, 10, 15), pts)

    def test_shown_share_counts_points_inside_the_viewport(self):
        self.assertEqual(N.shown_share([(0, 0), (100, 50), (101, 10), (-1, 10)], (100, 50)), 0.5)
        self.assertEqual(N.shown_share([], (100, 50)), 0.0)

    def test_aimed_at_means_the_view_centre_is_on_the_model(self):
        self.assertTrue(N.aimed_at([(-500, -500), (700, 900)], (200, 100)))  # a close-up: the model fills the view
        self.assertFalse(N.aimed_at([(300, 10), (400, 60)], (200, 100)))  # the model is off to the right
        self.assertFalse(N.aimed_at([], (200, 100)))

    def test_default_camera_is_unframed(self):
        self.assertTrue(N.is_unframed_camera((0, 0, 1), (0, 0, 0, 1), 4.1421356))
        self.assertTrue(N.is_unframed_camera((0, 0, 1), (0, 0, 0, -1)))
        self.assertFalse(N.is_unframed_camera((0, 0, 1), (0, 0, 0, 1), 30.0))
        self.assertFalse(N.is_unframed_camera((461, -832, 458), (0.4, 0.2, 0.3, 0.8), 761.0))
        self.assertFalse(N.is_unframed_camera((0, 0, 1), (0.38, 0, 0, 0.92), 4.1421356))

    def test_start_camera_after_a_stray_wheel_notch_is_unframed_bug2894(self):
        """Lane E2: one wheel notch before the open's framing (live TRIAGE r1 and W6/E2 reproducer: height 5.059 at
        (0.27, 0.09..0.13)) kept a camera that showed 8% of a 5 m cylinder; up to three notches still count."""
        self.assertTrue(N.is_unframed_camera((0.266, 0.093, 1.0), (0, 0, 0, 1), 5.0592))
        self.assertTrue(N.is_unframed_camera((0.27, 0.13, 1.0), (0, 0, 0, 1), 5.059))
        self.assertTrue(N.is_unframed_camera((-1.5, 2.0, 1.0), (0, 0, 0, 1), 4.1421356 / 1.8))
        self.assertFalse(N.is_unframed_camera((0, 0, 1), (0, 0, 0, 1), 4.1421356 * 2.0))  # more than three notches
        self.assertFalse(N.is_unframed_camera((90, 90, 1), (0, 0, 0, 1), 5.0))  # moved far away: someone framed it
        self.assertFalse(N.is_unframed_camera((0.27, 0.13, 57.0), (0, 0, 0, 1), 5.059))  # a real top view's distance
        self.assertFalse(N.is_unframed_camera((0.3, 0, 1), (0, 0, 0, 1)))  # no height known: exactly the start

    def test_unframed_camera_is_fitted_bug2894(self):
        self.assertTrue(N.needs_fit(True, 0.0, False))
        self.assertTrue(N.needs_fit(True, 1.0, True))  # even when a tiny model happens to sit in the default view

    def test_genuine_close_up_is_kept_f1d(self):
        self.assertFalse(N.needs_fit(**F1D))

    def test_camera_showing_most_of_the_model_is_kept(self):
        self.assertFalse(N.needs_fit(False, 0.528, True))  # the drone's saved camera once drawn (BUG-2896 probe)
        self.assertFalse(N.needs_fit(False, 0.6, False))

    def test_camera_that_misses_the_model_is_fitted(self):
        self.assertTrue(N.needs_fit(False, 0.0, False))
        self.assertTrue(N.needs_fit(False, 0.3, False))


class FakeView:
    def __init__(self):
        self.fits = 0

    def fitAll(self):
        self.fits += 1


class FakeHost:
    def __init__(self, bounds=(0, 0, 0, 1, 1, 1), seen=None):
        self.view = FakeView()
        self.docs = {"D": object()}
        self.bounds = bounds
        self.seen = seen or {"unframed": True, "shown": 0.0, "aimed": False}
        self.drawn = []  # callbacks waiting for the display queue
        self.queue = []
        self.measured = 0

    def has_document(self, name):
        return name in self.docs

    def active_view(self, name):
        return self.view if name in self.docs else None

    def later(self, fn):
        self.queue.append(fn)

    def when_drawn(self, fn):
        self.drawn.append(fn)

    def document(self, name):
        return self.docs[name]

    def visible_bounds(self, document):
        return self.bounds

    def framing(self, view, bounds):
        self.measured += 1
        return dict(self.seen)

    def draw(self):
        while self.drawn:
            self.drawn.pop(0)()


class Frame(unittest.TestCase):
    def test_frame_waits_for_the_display_meshes(self):
        host, guard = FakeHost(), N.LifecycleGuard()
        N.frame("D", host=host, guard=guard)
        self.assertEqual(host.view.fits, 0)  # nothing drawn yet: a fit now sees an empty scene (BUG-2816)
        host.draw()
        self.assertEqual(host.view.fits, 1)
        self.assertEqual(guard.ring[0]["op"], "frame")
        self.assertEqual(guard.ring[0]["phase"], "fit")

    def test_saved_camera_that_shows_the_model_is_kept(self):
        host, guard = FakeHost(seen=F1D), N.LifecycleGuard()
        self.assertFalse(N.frame_now("D", host=host, guard=guard))
        self.assertEqual(host.view.fits, 0)
        self.assertEqual(guard.ring[-1]["phase"], "kept")
        self.assertEqual(guard.ring[-1]["shown"], 0.24)

    def test_always_fits_without_measuring(self):
        host = FakeHost(seen=F1D)
        self.assertTrue(N.frame_now("D", always=True, host=host, guard=N.LifecycleGuard()))
        self.assertEqual((host.view.fits, host.measured), (1, 0))

    def test_nothing_visible_or_closed_document_is_left_alone(self):
        host = FakeHost(bounds=None)
        self.assertFalse(N.frame_now("D", always=True, host=host, guard=N.LifecycleGuard()))
        host = FakeHost()
        N.frame("D", always=True, host=host, guard=N.LifecycleGuard())
        host.docs.clear()  # closed before its meshes were drawn
        host.draw()
        self.assertEqual(host.view.fits, 0)

    def test_fit_inside_another_lifecycle_call_is_requeued(self):
        host, guard = FakeHost(), N.LifecycleGuard()
        with guard.call("close_document", "X"):
            N.frame_now("D", always=True, host=host, guard=guard)
        self.assertEqual(host.view.fits, 0)
        while host.queue:
            host.queue.pop(0)()
        self.assertEqual(host.view.fits, 1)


class Thing:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class FirstFeature(unittest.TestCase):
    def setUp(self):
        onboarding._AWAITING_FIRST.clear()
        self.addCleanup(onboarding._AWAITING_FIRST.clear)
        self.doc = Thing(Name="Unnamed", Restoring=False, FileName="")
        self.gui = Thing(getInEdit=lambda: None)
        self.frame = Mock()

    def solid(self, faces=6, visible=True):
        shape = Thing(isNull=lambda: False, countElement=lambda kind: faces)
        return Thing(Document=self.doc, Shape=shape, ViewObject=Thing(Visibility=visible))

    def test_first_solid_of_a_new_document_is_framed_once_bug2895(self):
        onboarding._AWAITING_FIRST.add("Unnamed")
        self.assertTrue(onboarding.first_feature(self.solid(), self.frame, self.gui))
        self.frame.assert_called_once_with("Unnamed", always=True)
        self.assertFalse(onboarding.first_feature(self.solid(), self.frame, self.gui))
        self.frame.assert_called_once()

    def test_sketch_or_hidden_shape_is_not_a_first_feature(self):
        onboarding._AWAITING_FIRST.add("Unnamed")
        self.assertFalse(onboarding.first_feature(self.solid(faces=0), self.frame, self.gui))
        self.assertFalse(onboarding.first_feature(self.solid(visible=False), self.frame, self.gui))
        self.frame.assert_not_called()
        self.assertIn("Unnamed", onboarding._AWAITING_FIRST)  # still waiting for the real one

    def test_no_camera_move_under_an_edit_in_progress(self):
        onboarding._AWAITING_FIRST.add("Unnamed")
        editing = Thing(getInEdit=lambda: object())
        self.assertFalse(onboarding.first_feature(self.solid(), self.frame, editing))
        self.frame.assert_not_called()
        self.assertTrue(onboarding.first_feature(self.solid(), self.frame, self.gui))

    def test_opened_document_is_left_to_the_open(self):
        for restoring, filename in ((True, ""), (False, "C:/m.foamcad")):
            onboarding._AWAITING_FIRST.add("Unnamed")
            self.doc.Restoring, self.doc.FileName = restoring, filename
            self.assertFalse(onboarding.first_feature(self.solid(), self.frame, self.gui))
            self.assertNotIn("Unnamed", onboarding._AWAITING_FIRST)
        self.frame.assert_not_called()

    def test_document_not_awaited_is_ignored(self):
        self.assertFalse(onboarding.first_feature(self.solid(), self.frame, self.gui))
        self.frame.assert_not_called()

    def test_observer_tracks_created_and_deleted_documents(self):
        obs = onboarding._OpenObserver()
        onboarding._AWAITING_FIRST.add("Unnamed")
        obs.slotDeletedDocument(self.doc)
        self.assertNotIn("Unnamed", onboarding._AWAITING_FIRST)
        obs.slotChangedObject(Thing(Document=None), "Shape")  # nothing awaited, nothing broken


class ImportFraming(unittest.TestCase):
    def test_successful_import_is_framed_bug2760(self):
        fit = Mock()
        open_router._imported("a.step", "Doc", frame=fit)(Thing(succeeded=True, needs_review=False))
        fit.assert_called_once_with("Doc", always=True)

    def test_review_import_is_framed_too(self):
        fit = Mock()
        open_router._imported("a.step", "Doc", frame=fit)(Thing(succeeded=False, needs_review=True))
        fit.assert_called_once_with("Doc", always=True)

    def test_failed_import_is_not_framed(self):
        fit = Mock()
        fake = types.ModuleType("FoamApp")
        fake.Console = Thing(PrintWarning=Mock())
        with patch_modules({"FoamApp": fake}):
            open_router._imported("a.step", "Doc", frame=fit)(Thing(succeeded=False, needs_review=False))
        fit.assert_not_called()
        fake.Console.PrintWarning.assert_called_once()


def _ortho_pixels(position, axis, angle, height, bounds, size):
    """The 125 grid points of ``bounds`` on a viewport of ``size`` seen by an orthographic Coin camera (position,
    orientation axis + angle in radians, height; viewportMapping ADJUST_CAMERA), as getPointOnViewport gives them."""
    import math
    n = math.sqrt(sum(a * a for a in axis))
    s = math.sin(angle / 2.0)
    x, y, z, w = (axis[0] / n * s, axis[1] / n * s, axis[2] / n * s, math.cos(angle / 2.0))

    def rot(v):
        tx, ty, tz = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
        return (v[0] + w * tx + (y * tz - z * ty), v[1] + w * ty + (z * tx - x * tz), v[2] + w * tz + (x * ty - y * tx))

    right, up = rot((1, 0, 0)), rot((0, 1, 0))
    aspect = size[0] / size[1]
    vw, vh = (height * aspect, height) if aspect >= 1 else (height, height / aspect)
    out = []
    for p in N.grid_points(bounds):
        r = [p[i] - position[i] for i in range(3)]
        u, v = sum(r[i] * right[i] for i in range(3)), sum(r[i] * up[i] for i in range(3))
        out.append(((u / vw + 0.5) * size[0], (v / vh + 0.5) * size[1]))
    return out


class Bug3763StaleCloseUp(unittest.TestCase):
    """BUG-3763: Pavilion_Shell.FCStd opened on its saved camera, a 4 m patch of the 106 m shell: aimed at the model,
    so L7 R-001 kept it as a close-up. A camera that covers almost none of the model's screen box is fitted; the
    audit's genuine close-up (F1d) is still kept."""

    # GuiDocument.xml of N:/FoamCAD/Pavilion_Shell.FCStd: the saved OrthographicCamera
    PAVILION_CAMERA = ((-21580.422, -31325.465, -13150.721), (0.26321736, -0.54136217, -0.79852587), 2.6268814,
                       4011.9294)
    # its only shown body, Pavilion_Shell_vents50 (box of the vertices of its saved BRep)
    PAVILION_BOX = (-53038.96, -28078.2, -500.0, 53100.0, 28078.2, 3900.0)

    def seen(self, pixels, size):
        return {"unframed": False, "shown": N.shown_share(pixels, size), "aimed": N.aimed_at(pixels, size),
                "covered": N.covered_share(pixels, size)}

    def test_covered_share(self):
        self.assertEqual(N.covered_share([(0, 0), (200, 100)], (100, 100)), 0.5)
        self.assertEqual(N.covered_share([(-100, -100), (300, 300)], (100, 100)), 1 / 16)
        self.assertEqual(N.covered_share([(500, 0), (600, 50)], (100, 100)), 0.0)
        self.assertEqual(N.covered_share([(10, 10), (10, 90)], (100, 100)), 1.0)  # edge-on: one pixel wide
        self.assertEqual(N.covered_share([], (100, 100)), 1.0)

    def test_the_pavilion_camera_is_fitted_on_every_window_shape(self):
        for size in ((1000, 1000), (1600, 900), (2560, 1080), (900, 1400)):
            pixels = _ortho_pixels(*self.PAVILION_CAMERA, self.PAVILION_BOX, size)
            seen = self.seen(pixels, size)
            self.assertTrue(seen["aimed"], size)  # why R-001 alone kept it
            self.assertLess(seen["covered"], N.CLOSE_UP_MIN, size)
            self.assertTrue(N.needs_fit(**seen), (size, seen))

    def test_the_audit_close_up_is_still_kept_f1d(self):
        # a 100 mm box seen from the top, 30 mm high, aimed at (90, 90)
        for size in ((1000, 1000), (1600, 900), (2560, 1080), (900, 1400)):
            pixels = _ortho_pixels((90.0, 90.0, 500.0), (0, 0, 1), 0.0, 30.0, (0, 0, 0, 100, 100, 100), size)
            seen = self.seen(pixels, size)
            self.assertGreater(seen["covered"], N.CLOSE_UP_MIN, size)
            self.assertFalse(N.needs_fit(**seen), (size, seen))

    def test_a_camera_without_the_covered_share_keeps_the_old_rule(self):
        self.assertFalse(N.needs_fit(False, 0.0, True))
        self.assertTrue(N.needs_fit(False, 0.0, True, 0.001))
        self.assertFalse(N.needs_fit(False, 0.6, True, 0.001))  # it shows most of the grid: not a corner


if __name__ == "__main__":
    unittest.main()
