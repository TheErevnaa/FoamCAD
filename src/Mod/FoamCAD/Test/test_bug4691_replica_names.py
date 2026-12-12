"""BUG-4691: a worker replica that lacks one of the master's objects answers `resync`, whatever its seq says.

Edit 3D Sketch was refused "No object named 'Sketch3D'" on a replica at the master's seq, right after the sketch
was made; the task now carries the master's object names and a replica without one of them is copied again."""
from __future__ import annotations

import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from foamcad.replica.messages import TaskRequest  # noqa: E402
from foamcad.sched import worker_facade  # noqa: E402
from foamcad.sched.executors import ExecutorBase  # noqa: E402


class _Doc:
    def __init__(self, names):
        self.Name = "Replica"
        self.Objects = [types.SimpleNamespace(Name=n) for n in names]


class _Api:
    def __init__(self, seq=7):
        self._seq = seq

    def seq(self, doc):
        return self._seq

    def doc_uuid(self, doc):
        return "uid"


class MissingNames(unittest.TestCase):
    def _worker(self, names):
        worker = worker_facade.TaskWorker(_Api())
        worker.replica.doc = _Doc(names)
        return worker

    def test_a_replica_without_a_master_object_resyncs_and_turns_dirty(self):
        worker = self._worker(["Box"])
        reply = worker.run_task(TaskRequest("t1", "uid", 7, {"names": ["Box", "Sketch3D"]}))
        self.assertEqual(reply.status, "resync")
        self.assertEqual(reply.report["missing"], ["Sketch3D"])
        self.assertTrue(worker.dirty, "the replica is not trusted until the master copies it again")

    def test_objects_only_the_replica_has_are_left_alone(self):
        self.assertEqual(worker_facade._missing_names(_Doc(["Box", "Extra"]), ["Box"]), [])

    def test_a_request_without_names_is_not_checked(self):
        self.assertEqual(worker_facade._missing_names(_Doc([]), None), [])

    def test_the_resync_detail_names_the_missing_objects(self):
        executor = ExecutorBase.__new__(ExecutorBase)
        reply = types.SimpleNamespace(status="resync", report={"missing": ["Sketch3D"]})
        self.assertEqual(ExecutorBase.to_report(executor, None, reply).detail, "replica lacks Sketch3D")

    def test_every_task_but_a_preview_carries_the_names(self):
        text = (ROOT / "foamcad/sched/executors.py").read_text(encoding="utf-8")
        self.assertIn('body["names"] = sorted(o.Name for o in getattr(doc, "Objects", ()))', text)


if __name__ == "__main__":
    unittest.main()
