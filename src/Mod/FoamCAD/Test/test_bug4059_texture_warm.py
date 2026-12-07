# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4059: every CAD.APPEARANCE.SET caller finds the gallery picture drawn off the GUI thread.

The Appearance form drew its picture on a worker; MCP and command calls drew it inside the facade op, on the GUI
thread (about 340 ms on first use). `textures.warm_gallery` now draws and writes the whole gallery on a worker
once start-up is done (InitGui schedules it), and a caller that asks while the worker draws waits for that draw
instead of drawing too. Runs without FoamCAD."""

from __future__ import annotations

import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.scene import model as m  # noqa: E402
from foamcad.scene import textures as tx  # noqa: E402


class GalleryWarm(unittest.TestCase):
    def setUp(self):
        self.saved = dict(tx._GALLERY_CACHE), list(tx._WARM)
        tx._GALLERY_CACHE.clear()
        tx._WARM.clear()
        self.folder = tempfile.TemporaryDirectory()

    def tearDown(self):
        for thread in tx._WARM:
            thread.join(60)
        tx._GALLERY_CACHE.clear()
        tx._GALLERY_CACHE.update(self.saved[0])
        tx._WARM[:] = self.saved[1]
        self.folder.cleanup()

    def test_the_warm_draws_every_picture_on_a_worker_and_the_op_path_draws_none(self):
        real, threads = tx._draw, []

        def draw(picture, size):
            threads.append(threading.current_thread())
            return real(picture, 16)  # small: the test is about where it is drawn, not the pixels
        with mock.patch.object(tx, "_draw", draw):
            warm = tx.warm_gallery(self.folder.name)
            self.assertIs(tx.warm_gallery(self.folder.name), warm)  # once per process, not a second worker
            warm.join(60)
        self.assertFalse(warm.is_alive())
        self.assertEqual(len(threads), len(m.TEXTURE_GALLERY))
        self.assertTrue(all(t is warm for t in threads))
        self.assertTrue(all(t is not threading.main_thread() for t in threads))
        with mock.patch.object(tx, "_draw", side_effect=AssertionError("drawn on the caller's thread")):
            for name in m.TEXTURE_GALLERY:  # what CAD.APPEARANCE.SET calls, from any caller
                path, source = tx.image_for(name, self.folder.name)
                self.assertTrue(Path(path).is_file())
                self.assertEqual(source, Path(path).name)

    def test_a_caller_during_the_warm_waits_for_its_draw(self):
        started, release, calls = threading.Event(), threading.Event(), []
        real = tx._draw

        def slow(picture, size):
            calls.append((picture, threading.current_thread().name))
            started.set()
            release.wait(30)
            return real(picture, 16)
        with mock.patch.object(tx, "_draw", slow):
            worker = threading.Thread(target=tx.gallery_png, args=("Wood",), name="warm")
            worker.start()
            self.assertTrue(started.wait(30))
            threading.Timer(0.2, release.set).start()
            data = tx.gallery_png("Wood")
            worker.join(30)
        self.assertEqual(calls, [("Wood", "warm")])  # drawn once, by the worker
        self.assertTrue(data.startswith(b"\x89PNG"))

    def test_a_failed_draw_is_drawn_again_by_the_caller(self):
        with mock.patch.object(tx, "_draw", side_effect=RuntimeError("boom")):
            tx.warm_gallery(self.folder.name).join(60)
        self.assertNotIn(("Wood", tx.GALLERY_PIXELS), tx._GALLERY_CACHE)
        real = tx._draw
        with mock.patch.object(tx, "_draw", lambda picture, size: real(picture, 16)):
            self.assertTrue(tx.gallery_png("Wood").startswith(b"\x89PNG"))
            again = tx.warm_gallery(self.folder.name)  # a failed warm may run again
            again.join(60)
        self.assertTrue(all((n, tx.GALLERY_PIXELS) in tx._GALLERY_CACHE for n in m.TEXTURE_GALLERY))

    def test_the_pictures_are_the_same_bytes_from_a_worker(self):
        out = {}
        worker = threading.Thread(target=lambda: out.setdefault("w", tx._draw("Checker", 24)))
        worker.start()
        worker.join(60)
        self.assertEqual(out["w"], tx._draw("Checker", 24))

    def test_after_the_warm_the_first_call_is_fast(self):
        tx.warm_gallery(self.folder.name).join(120)
        started = time.perf_counter()
        for name in m.TEXTURE_GALLERY:
            tx.image_for(name, self.folder.name)
        elapsed = time.perf_counter() - started
        # a cold draw of one picture is ~340 ms; six pictures from the cache and the written files are a read each
        self.assertLess(elapsed, 0.25, "%.3f s" % elapsed)


class StartupSchedule(unittest.TestCase):
    def test_init_gui_starts_the_warm_on_a_timer(self):
        text = (Path(__file__).resolve().parents[1] / "InitGui.py").read_text(encoding="utf-8")
        self.assertRegex(text, re.compile(r"QTimer\.singleShot\(_textures\.WARM_AFTER_MS, _textures\.warm_gallery\)"))
        self.assertGreater(tx.WARM_AFTER_MS, 0)

    def test_textures_stays_free_of_gui(self):
        text = Path(tx.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(text, re.compile(r"^\s*(from|import)\s+(Gui|PySide|FoamGui)", re.M))


if __name__ == "__main__":
    unittest.main()
