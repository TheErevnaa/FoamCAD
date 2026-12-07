# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 11 lane A, rows from the R15 replays. Plain CPython.

BUG-4392: on the drone (PullResult.Face1, Shell 1.9 mm, 87 s) the refusal named the faces that cannot be offset but
not that the thickness method was stopped at the 60 s kernel deadline.

BUG-4389: every launch hung about 5 s in ``QSplashScreen::finish``: the ribbon's ``QIcon(path)`` calls opened about
600 SVG files cold on the GUI thread (``QSvgIconEngine::addFile`` -> ``NtCreateFile``). The files are now read on
background threads from InitGui, before the ribbon is built.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import features  # noqa: E402
from foamcad.cad.closed_shell import TIMED_OUT  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.cad.occt_threads import STOPPED_TEXT  # noqa: E402
from foamcad.direct import handlers as direct_handlers  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402

TIGHT = ("DIRECT.SHELL: Face43 and Face45 (each a freeform surface) cannot be offset inward by 1.9 mm, nor by "
         "0.19 mm. Shell a simpler body")


class ShellDeadlineIsSaid(unittest.TestCase):
    def run_shell(self, tried):
        body = SimpleNamespace(Label="PullResult", Name="PullResult", Shape=SimpleNamespace(Faces=[object()] * 49))
        ctx = SimpleNamespace(command=SimpleNamespace(command_id="DIRECT.SHELL", params={
            "base": "PullResult", "faces": [1], "thickness": Quantity(1.9, "mm"), "inward": True}))
        failed = GeometryError("CAD.SHELL: PullResult could not be hollowed at 1.9 mm: ...",
                               diagnostics=[{"kind": "shell_failed", "object": "PullResult", "tried": tried}])
        with mock.patch.object(direct_handlers, "_object", return_value=body), \
                mock.patch.object(features, "refuse_crossing", lambda *a: None), \
                mock.patch.object(direct_handlers, "_thickness_ok", return_value=False), \
                mock.patch.object(direct_handlers, "_push", side_effect=GeometryError(TIGHT)), \
                mock.patch.object(features, "shell", side_effect=failed):
            with self.assertRaises(GeometryError) as caught:
                direct_handlers.direct_shell(ctx)
        return str(caught.exception)

    def test_a_thickness_stopped_at_the_deadline_is_said_beside_the_faces(self):
        said = self.run_shell([f"Part::Thickness: {STOPPED_TEXT} (60 s)", "no solid"])
        self.assertIn("Face43 and Face45 (each a freeform surface) cannot be offset inward", said)
        self.assertIn("did not finish within its 60 s time budget", said)

    def test_a_closed_shell_rung_stopped_at_the_deadline_is_said_too(self):
        said = self.run_shell(["BRep_API: command not done", f"{TIMED_OUT} (60 s)"])
        self.assertIn("did not finish within its 60 s time budget", said)

    def test_no_deadline_no_budget_text(self):
        said = self.run_shell(["BRep_API: command not done", "no solid"])
        self.assertIn("cannot be offset inward", said)
        self.assertNotIn("time budget", said)


class IconFilesPrefetched(unittest.TestCase):
    def setUp(self):
        from Gui import icon_cache
        self.icon_cache = icon_cache
        self.saved = icon_cache._PREFETCH[0]
        icon_cache._PREFETCH[0] = None
        self.addCleanup(icon_cache._PREFETCH.__setitem__, 0, self.saved)

    def test_every_stock_icon_file_is_read_once_off_the_gui_thread(self):
        import tempfile
        import threading

        files = self.icon_cache.icon_files()
        self.assertGreater(len(files), 500)
        self.assertFalse([p for p in files if p.startswith(":")])
        self.assertEqual(len(files), len(set(files)))
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for index in range(20):
                paths.append(str(Path(tmp) / f"i{index}.svg"))
                Path(paths[-1]).write_bytes(b"<svg/>")
            readers = []
            real = self.icon_cache._read_all

            def spy(share):
                readers.append(threading.get_ident())
                return real(share)

            with mock.patch.object(self.icon_cache, "_read_all", spy):
                threads = self.icon_cache.prefetch_files(paths + [str(Path(tmp) / "missing.svg")])
                for thread in threads:
                    thread.join(10)
                self.assertIs(self.icon_cache.prefetch_files(), threads)   # once per process
        self.assertNotIn(threading.get_ident(), readers)
        self.assertEqual(self.icon_cache.PREFETCHED[-1][:2], (20, 20 * len(b"<svg/>")))

    def test_initgui_starts_it_before_the_commands_and_the_ribbon(self):
        source = (Path(__file__).resolve().parents[1] / "InitGui.py").read_text(encoding="utf-8")
        start = source.index("    prefetch_files()")
        self.assertLess(start, source.index("_COMMANDS = _register_commands()"))
        self.assertLess(start, source.rindex("_install_gui_shell()"))


if __name__ == "__main__":
    unittest.main()
