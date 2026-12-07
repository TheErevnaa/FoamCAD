# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2226 / BUG-2243 (quiet block QRUN-20261203-ERE3).

BUG-2226: async_display_gui_check's G1 stalls named no stage, so a miss could not be told apart between the display
pipeline (apply slices <= 7 ms there) and the draw of the mesh itself. Each GL render pass of the scene graph is now
a stall-monitor span "render", and every window prints how many of its stalls a render pass covered.

BUG-2243: the row is the status-bar frame-time chip, which async_display never reads. bug2243_frame_chip_gui_check
compares the chip with the view's frameSwapped count (bar: within 20 %). Plain CPython."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import ast
import contextlib
import importlib.util
import io
import sys
import time
import types
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
from Gui.frame_sampler import FrameSampler  # noqa: E402

ASYNC = MODULE / "Test" / "async_display_gui_check.py"
CHIP = MODULE / "Test" / "bug2243_frame_chip_gui_check.py"


def _async_parts(recorded):
    """RenderStamp, render_share and attribution_line from the check (it runs main() at import, so not imported)."""
    tree = ast.parse(ASYNC.read_text(encoding="utf-8"))
    keep = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))
            and n.name in ("RenderStamp", "render_share", "attribution_line")]
    stall = types.SimpleNamespace(record=lambda *args: recorded.append(args))
    namespace = {"time": time, "stall_monitor": stall, "FoamGui": types.SimpleNamespace()}
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(ASYNC), "exec"), namespace)  # noqa: S102
    return namespace


class _Action:
    def __init__(self, gl):
        self.gl = gl


class RenderAttributionTests(unittest.TestCase):
    def setUp(self):
        self.recorded = []
        self.ns = _async_parts(self.recorded)

    def test_a_render_pass_becomes_a_render_span(self):
        stamp = self.ns["RenderStamp"]()
        stamp._gl = lambda action: action.gl
        stamp._begin(None, _Action(True))
        stamp._end(None, _Action(False))  # a pick or bounding-box action is not a draw
        self.assertEqual(self.recorded, [])
        stamp._end(None, _Action(True))
        self.assertEqual(len(stamp.passes), 1)
        name, owner, ms, _detail = self.recorded[0]
        self.assertEqual((name, owner), ("render", "coin"))
        self.assertGreaterEqual(ms, 0.0)
        stamp._end(None, _Action(True))  # a tail without a head records nothing
        self.assertEqual(len(self.recorded), 1)

    def test_without_a_view_the_window_still_runs(self):
        stamp = self.ns["RenderStamp"]().attach()  # FoamGui has no ActiveDocument here
        self.assertIsNone(stamp.root)
        stamp.detach()

    def test_render_share_and_the_summary_line(self):
        share = self.ns["render_share"]
        drawn = {"blocked_ms": 80.0, "stages": [{"stage": "render", "overlap_ms": 75.0}]}
        other = {"blocked_ms": 20.0, "stages": [{"stage": "native.fit_all", "overlap_ms": 0.2}]}
        self.assertGreaterEqual(share(drawn), 0.9)
        self.assertEqual(share(other), 0.0)
        self.assertEqual(share({"blocked_ms": 20.0, "stages": [{"stage": "render", "overlap_ms": 50.0}]}), 1.0)
        window = types.SimpleNamespace(render=types.SimpleNamespace(passes=[3.0, 70.0, 12.0]),
                                       events=[drawn, other, {"blocked_ms": 17.0, "stages": []}],
                                       cpu=[78.0, 18.0, 2.0], threshold=16.0)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.ns["attribution_line"](window)
        self.assertIn("render passes 3 (longest 70.0 ms, over 16 ms: 1)", out.getvalue())
        self.assertIn("mostly inside a render pass: 1 of 2", out.getvalue())

    def test_the_check_attaches_the_stamp_per_window_and_keeps_its_bars(self):
        source = ASYNC.read_text(encoding="utf-8")
        self.assertIn("self.render = RenderStamp().attach()", source)
        self.assertIn("self.render.detach()", source)
        self.assertEqual(source.count("    attribution_line(w"), 3)  # judge(), the idle baseline and G1d (BUG-4471)
        self.assertIn("BLOCK_LIMIT_MS = 50.0", source)
        self.assertIn("SLOW_TURN_RATIO = 0.01", source)


class FrameChipCheckTests(unittest.TestCase):
    def _load(self):
        stubs = {name: types.ModuleType(name) for name in ("FoamApp", "FoamGui", "Part")}
        pyside = types.ModuleType("PySide6")
        pyside.QtCore, pyside.QtWidgets = types.ModuleType("PySide6.QtCore"), types.ModuleType("PySide6.QtWidgets")
        stubs.update({"PySide6": pyside, "PySide6.QtCore": pyside.QtCore, "PySide6.QtWidgets": pyside.QtWidgets})
        with patch_modules(stubs):
            spec = importlib.util.spec_from_file_location("bug2243_chip_under_test", CHIP)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)  # not the run name: main() does not run
        return module

    def test_swap_rate(self):
        check = self._load()
        self.assertEqual(check.swap_fps([]), 0.0)
        self.assertAlmostEqual(check.swap_fps([i / 30.0 for i in range(31)]), 30.0)
        self.assertEqual(check.TOLERANCE, 0.20)

    def test_the_fixed_sampler_meets_the_bar_and_the_old_count_does_not(self):
        check = self._load()
        frames = [i / 30.0 for i in range(120)]  # 30 frames a second put on screen
        fixed, old = FrameSampler(), FrameSampler(merge_gap_s=0.0)
        for start in frames:  # three GL passes per frame, 1 ms apart (extra passes, the nav cube's action)
            for k in range(3):
                fixed.frame(start + k * 0.001)
                old.frame(start + k * 0.001)
        real = check.swap_fps(frames)
        self.assertLessEqual(abs(fixed.stats()["fps"] / real - 1.0), check.TOLERANCE)
        self.assertGreater(abs(old.stats()["fps"] / real - 1.0), check.TOLERANCE)

    def test_listed_and_run_alone(self):
        source = CHIP.read_text(encoding="utf-8")
        self.assertIn("frameSwapped", source)
        self.assertIn('__name__ in ("__main__", "bug2243_frame_chip_gui_check")', source)
        self.assertIn("sys.exit(1 if FAILED else 0)", source)
        cmake = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("Test/bug2243_frame_chip_gui_check.py", cmake)
        self.assertIn("Test/test_bug2226_2243_display_attribution.py", cmake)


if __name__ == "__main__":
    unittest.main()
