# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2263 / BUG-2274: a blend OCCT refused is diagnosed in the worker, bounded by its cost, and not retried in the GUI."""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import handlers  # noqa: E402
from foamcad.cad.offload_result import PrecomputedResult  # noqa: E402
from foamcad.cad.offload_tasks import ShapeTask  # noqa: E402


class _Edge:
    Vertexes = ()


class _Shape:
    Edges = [_Edge(), _Edge(), _Edge(), _Edge()]


def _diagnose(attempt_s):
    calls = []

    def works(shape, type_id, edges, size, size2):
        calls.append(len(edges))
        return True

    with mock.patch.object(handlers, "_blend_works", works):
        text = handlers._blend_diagnosis(_Shape(), "Part::Fillet", [1, 2, 3, 4], 3.0, 3.0, "radius", None, attempt_s)
    return calls, text


class BoundedDiagnosis(unittest.TestCase):
    def test_a_cheap_failure_is_diagnosed_in_full(self):
        calls, text = _diagnose(0.0)
        self.assertGreaterEqual(len(calls), 4)  # every edge alone, then the smaller sizes
        self.assertNotIn("diagnosis stopped", text)

    def test_an_expensive_failure_does_not_start_trials_that_cannot_finish(self):
        calls, text = _diagnose(100.0)  # a trial would cost ~25 s of a 20 s budget
        self.assertEqual(calls, [])
        self.assertIn("diagnosis stopped: the blend attempt took 100 s", text)

    def test_the_budget_is_a_share_of_the_attempt(self):
        self.assertEqual(handlers._TRIAL_COST_SHARE, 0.25)


class WorkerReport(unittest.TestCase):
    def _result(self, payload):
        task = ShapeTask("CAD.FILLET", "Part::Fillet", "Base", [], params={"edges": [1, 2], "radius_mm": 3.0})
        return PrecomputedResult("dir", task, payload)

    def test_a_failed_blend_report_carries_the_workers_diagnosis(self):
        pre = self._result({"ok": False, "error_kind": "blend_failed", "error": "StdFail_NotDone",
                            "attempt_s": 12.5, "diagnosis": "Edge1 fails alone.",
                            "blend_found": {"scope": "alone", "edges": [1]}})
        self.assertEqual(pre.blend_failure(), {"error": "StdFail_NotDone", "attempt_s": 12.5,
                                               "diagnosis": "Edge1 fails alone.",
                                               "found": {"scope": "alone", "edges": [1]}})

    def test_other_results_are_not_blend_failures(self):
        self.assertIsNone(self._result({"ok": True}).blend_failure())
        self.assertIsNone(self._result({"ok": False, "error_kind": "no_solids"}).blend_failure())

    def test_the_handler_only_trusts_a_report_for_the_same_edges_and_radius(self):
        pre = self._result({"ok": False, "error_kind": "blend_failed", "error": "x"})
        base = types.SimpleNamespace(Name="Base")
        ctx = types.SimpleNamespace(precomputed=pre)
        self.assertIsNotNone(handlers._worker_blend_failure(ctx, "Part::Fillet", base, [1, 2], 3.0))
        self.assertIsNone(handlers._worker_blend_failure(ctx, "Part::Fillet", base, [1, 3], 3.0))
        self.assertIsNone(handlers._worker_blend_failure(ctx, "Part::Fillet", base, [1, 2], 4.0))
        self.assertIsNone(handlers._worker_blend_failure(ctx, "Part::Chamfer", base, [1, 2], 3.0))
        self.assertIsNone(handlers._worker_blend_failure(types.SimpleNamespace(precomputed=None),
                                                         "Part::Fillet", base, [1, 2], 3.0))


class HandlerSource(unittest.TestCase):
    def test_a_worker_failure_skips_the_in_process_recompute(self):
        text = Path(handlers.__file__).read_text(encoding="utf-8")
        body = text[text.index("known = _worker_blend_failure"):text.index("def _rolling_fillet")]
        self.assertLess(body.index("raise GeometryError(known"), body.index("_recompute(ctx, obj)"))

    def test_the_worker_runs_the_diagnosis(self):
        text = (Path(handlers.__file__).parent / "offload_compute.py").read_text(encoding="utf-8")
        self.assertIn("_blend_diagnosis(", text)
        self.assertIn('payload["attempt_s"]', text)


class RollingBallBudget(unittest.TestCase):
    """BUG-3230: r 0.02 on the prop root (3 loops of 14.775 mm) traced 4432 stations and never finished."""

    def setUp(self):
        from foamcad.cad import rolling_fillet
        self.rf = rolling_fillet

    def test_a_tiny_radius_is_refused_at_once_with_the_radius_that_works(self):
        with self.assertRaises(self.rf.RollingBallError) as caught:
            self.rf.station_limit(3 * 14.775, 0.02)
        self.assertIn("4432 stations", str(caught.exception))
        self.assertIn("at least 0.148 mm", str(caught.exception))

    def test_the_budget_counts_every_loop_together(self):
        self.assertLess(14.775 / 0.075, self.rf.MAX_STATIONS)  # one loop alone would pass
        with self.assertRaises(self.rf.RollingBallError):
            self.rf.station_limit(3 * 14.775, 0.15)  # three loops at r 0.15 is 591 stations, at the edge
            self.rf.station_limit(4 * 14.775, 0.15)

    def test_the_radii_that_finished_are_still_accepted(self):
        for radius in (0.15, 0.3, 0.6):
            self.assertLessEqual(self.rf.station_limit(3 * 14.775, radius), self.rf.MAX_STATIONS)

    def test_fill_shape_checks_the_budget_before_tracing(self):
        import inspect
        text = inspect.getsource(self.rf.fill_shape)
        self.assertLess(text.index("station_limit("), text.index("_trace("))


if __name__ == "__main__":
    unittest.main()
