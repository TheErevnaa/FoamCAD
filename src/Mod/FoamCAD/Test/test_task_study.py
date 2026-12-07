# SPDX-License-Identifier: LGPL-2.1-or-later
"""Chunked parameter study (BUG-2212): rows survive a cancel, progress is rows done / total. Fakes only."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.param import study  # noqa: E402
from foamcad.replica import task_study  # noqa: E402

from test_param_study import _Study, mm  # noqa: E402


class _Artifact:
    kind = "parameter_study"

    def __init__(self, payload):
        self.payload = payload


class _Result:
    def __init__(self, rows, succeeded=True):
        self.succeeded = succeeded
        self.artifacts = [_Artifact({"measures": ["volume_mm3"], "rows": rows})] if rows is not None else []


class _Receipt:
    def __init__(self):
        self.done, self.outcome, self._cbs, self.cancelled = False, None, [], False

    def add_done_callback(self, cb):
        if self.done:
            cb(self)
        else:
            self._cbs.append(cb)

    def cancel(self):
        self.cancelled = True
        self.finish("cancelled")

    def finish(self, outcome):
        if not self.done:
            self.done, self.outcome = True, outcome
            for cb in self._cbs:
                cb(self)


def _rows(points, fail_at=None):
    out = []
    for p in points:
        bad = fail_at is not None and p.get("L") == fail_at
        out.append({"index": 1, "configuration": "", "status": "failed" if bad else "ok",
                    "reason": "no rebuild" if bad else "", "point": dict(p), "resolved": {},
                    "outputs": {} if bad else {"volume_mm3": 100.0 * p["L"]}})
    return out


class _Async:
    """submit() that parks each chunk; the test completes them one by one."""

    def __init__(self, fail_at=None):
        self.chunks, self.fail_at = [], fail_at

    def __call__(self, params, then):
        receipt = _Receipt()
        self.chunks.append((params, then, receipt))
        return receipt

    def complete(self, i=-1):
        params, then, receipt = self.chunks[i]
        then(_Result(_rows(params["points"], self.fail_at)))
        receipt.finish("committed")


def _params(n=6, **extra):
    return {"grid": {"L": [float(i) for i in range(1, n + 1)]}, "measures": ["volume"], **extra}


class StudyRunTests(unittest.TestCase):
    def test_plan_chunks_follow_single_run_order(self):
        names, chunks = task_study.plan(_params(5, configurations=["a", "b"]), chunk_size=2)
        self.assertEqual(names, ["a", "b"])
        self.assertEqual([(n, [p["L"] for p in ps]) for n, ps in chunks],
                         [("a", [1.0, 2.0]), ("a", [3.0, 4.0]), ("a", [5.0]),
                          ("b", [1.0, 2.0]), ("b", [3.0, 4.0]), ("b", [5.0])])

    def test_plan_limit_is_checked_on_the_whole_study(self):
        with self.assertRaises(study.StudyError):
            task_study.plan(_params(6, max_points=5))

    def test_default_chunk_size_bounds(self):
        self.assertEqual(task_study.default_chunk_size(3), 1)
        self.assertEqual(task_study.default_chunk_size(100), 5)
        self.assertEqual(task_study.default_chunk_size(5000), 25)

    def test_full_run_merges_chunks_and_reports_progress(self):
        submit, progress, done = _Async(fail_at=3.0), [], []
        run = task_study.StudyRun(_params(6), submit, chunk_size=2, on_progress=lambda a, b: progress.append((a, b)),
                                  on_done=lambda p, r: done.append(p)).start()
        self.assertEqual(len(submit.chunks), 1)
        self.assertNotIn("grid", submit.chunks[0][0])
        for _ in range(3):
            submit.complete()
        self.assertEqual(progress, [(2, 6), (4, 6), (6, 6)])
        payload = done[0]
        self.assertFalse(payload.get("partial"))
        self.assertEqual([r["index"] for r in payload["rows"]], [1, 2, 3, 4, 5, 6])
        self.assertEqual(payload["summary"], {"points": 6, "ok": 5, "failed": 1, "cancelled": 0})
        self.assertEqual(payload["digest"], study.digest(payload["rows"]))
        self.assertEqual(payload["parameters"], ["L"])
        self.assertTrue(run.finished)

    def test_cancel_keeps_finished_chunks_and_marks_partial(self):
        submit, done = _Async(), []
        run = task_study.StudyRun(_params(6), submit, chunk_size=2, on_done=lambda p, r: done.append(p)).start()
        submit.complete()                       # chunk 1 (points 1-2) done, chunk 2 submitted
        self.assertEqual(len(submit.chunks), 2)
        run.cancel()
        self.assertTrue(submit.chunks[1][2].cancelled)
        payload = done[0]
        self.assertTrue(payload["partial"] and payload["cancelled"])
        self.assertEqual(payload["summary"], {"points": 6, "ok": 2, "failed": 0, "cancelled": 4})
        self.assertEqual([r["status"] for r in payload["rows"]], ["ok", "ok"] + ["cancelled"] * 4)
        self.assertEqual(len(submit.chunks), 2)  # nothing submitted after the cancel

    def test_cancel_before_any_chunk_finishes(self):
        submit, done = _Async(), []
        run = task_study.StudyRun(_params(4), submit, chunk_size=2, on_done=lambda p, r: done.append(p)).start()
        run.cancel()
        self.assertEqual(done[0]["summary"]["cancelled"], 4)
        self.assertTrue(done[0]["partial"])

    def test_run_is_receipt_shaped_for_done_callbacks(self):
        submit, seen = _Async(), []
        run = task_study.StudyRun(_params(2), submit, chunk_size=2).start()
        run.add_done_callback(lambda r: seen.append(r.done))
        self.assertFalse(run.done)
        submit.complete()
        self.assertEqual(seen, [True])
        run.add_done_callback(lambda r: seen.append("late"))
        self.assertEqual(seen, [True, "late"])

    def test_cancel_after_finish_is_a_no_op(self):
        submit, done = _Async(), []
        run = task_study.StudyRun(_params(2), submit, chunk_size=2, on_done=lambda p, r: done.append(p)).start()
        submit.complete()
        run.cancel()
        self.assertEqual(len(done), 1)
        self.assertFalse(done[0].get("partial"))

    def test_crashed_chunk_keeps_earlier_rows_and_stops(self):
        submit, done = _Async(), []
        task_study.StudyRun(_params(6), submit, chunk_size=2, on_done=lambda p, r: done.append(p)).start()
        submit.complete()
        submit.chunks[1][2].finish("crashed")
        payload = done[0]
        self.assertTrue(payload["partial"])
        self.assertEqual(payload["summary"]["ok"], 2)
        self.assertIn("crashed", payload["rows"][-1]["reason"])

    def test_refused_first_chunk_gives_no_table_but_the_refusal(self):
        submit, done = _Async(), []
        task_study.StudyRun(_params(4), submit, chunk_size=2, on_done=lambda p, r: done.append((p, r))).start()
        refusal = _Result(None, succeeded=False)
        submit.chunks[0][2].result = refusal          # the scheduler hands a refusal over on the receipt
        submit.chunks[0][2].finish("rolled_back")
        self.assertIsNone(done[0][0])
        self.assertIs(done[0][1], refusal)

    def test_inline_submit_with_many_chunks_does_not_recurse(self):
        def inline(params, then):
            result = _Result(_rows(params["points"]))
            then(result)
            return result

        done = []
        task_study.StudyRun(_params(3000, max_points=3000), inline, chunk_size=1,
                            on_done=lambda p, r: done.append(p)).start()
        self.assertEqual(done[0]["summary"]["ok"], 3000)

    def test_configurations_are_passed_one_per_chunk_and_labelled(self):
        submit, done = _Async(), []
        task_study.StudyRun(_params(2, configurations=["a", "b"]), submit, chunk_size=2,
                            on_done=lambda p, r: done.append(p)).start()
        submit.complete()
        submit.complete()
        self.assertEqual([c[0]["configurations"] for c in submit.chunks], [["a"], ["b"]])
        self.assertEqual([r["configuration"] for r in done[0]["rows"]], ["a", "a", "b", "b"])
        self.assertEqual(done[0]["configurations"], ["a", "b"])

    def test_export_path_is_written_once_by_the_driver(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "s.csv")
            submit, done = _Async(), []
            task_study.StudyRun(_params(2, export_path=path), submit, chunk_size=1,
                                on_done=lambda p, r: done.append(p)).start()
            self.assertNotIn("export_path", submit.chunks[0][0])
            submit.complete()
            submit.complete()
            self.assertEqual(done[0]["exported_to"], path)
            self.assertEqual(len(Path(path).read_text().splitlines()), 3)


class TestChunkedMatchesSingleRun(_Study):
    """The real PARAM.STUDY.RUN handler, run as chunks, gives the table of one run (same digest)."""

    def _chunked(self, params, size):
        def submit(chunk, then):
            result = self.run_command("PARAM.STUDY.RUN", **chunk)
            then(result)
            return result

        done = []
        task_study.StudyRun(params, submit, chunk_size=size, on_done=lambda p, r: done.append(p)).start()
        return done[0]

    def test_grid_with_a_failing_point(self):
        params = {"grid": {"pad_length": [mm(10), mm(3), mm(20), mm(30), mm(12)]}}
        single = self.table(self.run_command("PARAM.STUDY.RUN", **params))
        for size in (1, 2, 5):
            chunked = self._chunked(params, size)
            self.assertEqual(chunked["rows"], single["rows"], size)
            self.assertEqual(chunked["digest"], single["digest"])
            self.assertEqual(chunked["summary"], single["summary"])

    def test_configurations(self):
        self.populate()
        params = {"grid": {"width": [mm(2), mm(6)]}, "configurations": ["M6", "M8", "M10"]}
        single = self.table(self.run_command("PARAM.STUDY.RUN", **params))
        chunked = self._chunked(params, 1)
        self.assertEqual(chunked["digest"], single["digest"])
        self.assertEqual(chunked["configurations"], single["configurations"])


if __name__ == "__main__":
    unittest.main()
