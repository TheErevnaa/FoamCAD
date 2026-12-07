# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4083: an agent's QUERY.DOCUMENT_INVENTORY must not run BRepCheck (`TopoShape.isValid`) on the GUI thread.

The live GUI answers a session query on its owner thread; BRepCheck of the 30 MB pavilion held the window there
(hang-41620-20261127-013925, CPU 93%). The owner thread now builds the inventory without validity and the session
thread fills `is_valid_shape` in afterwards (`isValid` releases the GIL). The answer is unchanged: every row still
carries `is_valid_shape`, True/False/None as before.
"""
from __future__ import annotations

import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.session import SessionService  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade  # noqa: E402
from foamcad.query import query_facade  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic.region import RegionTable  # noqa: E402


class _Shape:
    def __init__(self, valid, log):
        self.valid, self.log = valid, log
        self.Solids, self.Shells, self.Faces, self.Edges, self.Vertexes = (), (), [1, 2], [1], [1]
        self.Area = 4.0

    def isNull(self):
        return False

    def isClosed(self):
        return False

    def isValid(self):
        self.log.append(threading.current_thread().name)
        if self.valid is None:
            raise RuntimeError("an open compound")
        return self.valid


class _Object:
    def __init__(self, name, shape):
        self.Name = self.Label = name
        self.TypeId = "Part::Feature"
        self.State = []
        self.OutList = []
        self.InList = []
        self.Shape = shape


class _Document:
    def __init__(self, objects):
        self.Name = self.Label = "Doc"
        self.FileName = ""
        self.Restoring = False
        self.Objects = objects

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


def _facade(document):
    return Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                  capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(), document=document)


class InventoryValidityOffTheOwnerThread(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.document = _Document([_Object("Good", _Shape(True, self.log)), _Object("Bad", _Shape(False, self.log)),
                                   _Object("Open", _Shape(None, self.log))])
        self.facade = _facade(self.document)
        self.owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="owner-gui")
        self.addCleanup(self.owner.shutdown)

    def _rows(self, answer):
        self.assertEqual(answer["status"], "ANSWERED", answer.get("message"))
        return {row["name"]: row for row in answer["payload"]["objects"]}

    def test_a_live_session_checks_validity_on_its_own_thread_not_the_owner_thread(self):
        service = SessionService(self.facade, owner_mode="live_gui")
        service.set_owner_dispatcher(lambda callback: self.owner.submit(callback).result())
        answer = service.query({"query_id": "QUERY.DOCUMENT_INVENTORY"})
        rows = self._rows(answer)
        self.assertEqual({n: rows[n]["is_valid_shape"] for n in rows}, {"Good": True, "Bad": False, "Open": None})
        self.assertEqual(len(self.log), 3, self.log)
        self.assertFalse([name for name in self.log if name.startswith("owner-gui")], self.log)

    def test_the_answer_equals_the_one_measured_in_place(self):
        service = SessionService(self.facade, owner_mode="live_gui")
        service.set_owner_dispatcher(lambda callback: self.owner.submit(callback).result())
        live = self._rows(service.query({"query_id": "QUERY.DOCUMENT_INVENTORY"}))
        from foamcad.facade import Actor, Source
        from foamcad.query import Query
        here = query_facade(self.facade).execute(
            Query("QUERY.DOCUMENT_INVENTORY", Actor.AGENT, Source.API)).to_dict()
        self.assertEqual(live, self._rows(here))

    def test_headless_sessions_and_other_queries_are_unchanged(self):
        service = SessionService(self.facade)  # no owner dispatcher: answered here, validity included
        rows = self._rows(service.query({"query_id": "QUERY.DOCUMENT_INVENTORY"}))
        self.assertTrue(rows["Good"]["is_valid_shape"])
        from foamcad.query.read_models import shape_summary
        summary = shape_summary(_Shape(True, []))
        self.assertIs(summary["is_valid_shape"], True)
        self.assertIsNone(shape_summary(_Shape(True, []), validity=False)["is_valid_shape"])

    def test_a_refused_answer_is_left_alone(self):
        from foamcad.query.read_models import check_deferred_validity
        self.assertEqual(check_deferred_validity({"status": "REFUSED", "payload": None},
                                                 [("Good", _Shape(True, self.log))]), 0)
        self.assertEqual(self.log, [])


if __name__ == "__main__":
    unittest.main()
