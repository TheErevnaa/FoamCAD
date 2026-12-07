# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2219 (a): the staged apply's Python half (plain CPython, fake Part and document).

`FoamAppApi.prepare` (reply-path thread) queues every shape side file of a change set with Part's decode threads;
`apply` (GUI thread) runs the unchanged applyChangeSet and then forgets what it did not take, also when it is refused;
the pool executor calls `prepare` on the reader thread before it posts the reply; a discarded result is released.
"""
import io
import sys
import threading
import types
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.replica.changeset_api import ApiConflict, FoamAppApi  # noqa: E402


def _changeset(**entries) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Document.xml", "<Document/>")
        for name, data in entries.items():
            archive.writestr(name.replace("_", "."), data)
    return buffer.getvalue()


class _FakePart(types.ModuleType):
    def __init__(self, binary=True):
        super().__init__("Part")
        self.queued, self.dropped, self.threads = [], [], []
        if binary:
            self.prefetchBrep = self._prefetch
        else:
            self.prefetchBrep = lambda data: self._prefetch(data)

    def _prefetch(self, data, binary=False):
        self.queued.append((data, binary))
        self.threads.append(threading.get_ident())
        return True

    def dropBrepPrefetch(self, data, binary=False):
        self.dropped.append((data, binary))


class _Conflict(Exception):
    pass


class _Doc:
    def __init__(self, part, fail=False):
        self.part, self.fail, self.seen_queued = part, fail, None

    def applyChangeSet(self, data, **_kw):
        self.seen_queued = list(self.part.queued)   # the decode was queued before the commit step ran
        if self.fail:
            raise _Conflict("refused")
        return {"objects": 1}


class StagedApplyTests(unittest.TestCase):
    def setUp(self):
        self.saved = sys.modules.get("Part")
        self.part = _FakePart()
        sys.modules["Part"] = self.part
        self.api = FoamAppApi(types.SimpleNamespace(ChangeSetConflict=_Conflict))

    def tearDown(self):
        if self.saved is None:
            sys.modules.pop("Part", None)
        else:
            sys.modules["Part"] = self.saved

    def test_prepare_queues_each_shape_file_with_its_format(self):
        data = _changeset(PartShape_bin=b"B1", PartShape1_brp=b"T1", Sheet_xml=b"x")
        self.assertEqual(self.api.prepare(data, "k"), 2)
        self.assertEqual(sorted(self.part.queued), [(b"B1", True), (b"T1", False)])

    def test_apply_is_the_commit_step_and_forgets_what_it_did_not_take(self):
        data = _changeset(PartShape_bin=b"B1")
        self.api.prepare(data, "k")
        doc = _Doc(self.part)
        self.assertEqual(self.api.apply(doc, data, strict=False, record=True, adopt_seq=False, prepared="k"),
                         {"objects": 1})
        self.assertEqual(doc.seen_queued, [(b"B1", True)])
        self.assertEqual(self.part.dropped, [(b"B1", True)])
        self.assertEqual(self.api._prepared, {})

    def test_a_refused_apply_releases_its_prepared_shapes(self):
        data = _changeset(PartShape_bin=b"B1")
        self.api.prepare(data, "k")
        with self.assertRaises(ApiConflict):
            self.api.apply(_Doc(self.part, fail=True), data, strict=False, record=True, adopt_seq=False,
                           prepared="k")
        self.assertEqual(self.part.dropped, [(b"B1", True)])

    def test_a_build_without_binary_prefetch_decodes_in_apply_as_before(self):
        sys.modules["Part"] = part = _FakePart(binary=False)
        self.assertEqual(self.api.prepare(_changeset(PartShape_bin=b"B1"), "k"), 0)
        self.assertEqual(part.queued, [])
        sys.modules.pop("Part")
        self.assertEqual(self.api.prepare(_changeset(PartShape_bin=b"B1"), "k"), 0)

    def test_pool_reply_path_prepares_on_the_reader_thread(self):
        from foamcad.replica.messages import TaskReport
        from foamcad.sched.pool_executor import PoolExecutor
        posted = []
        executor = PoolExecutor.__new__(PoolExecutor)
        executor.api = self.api
        executor.scheduler = types.SimpleNamespace(post=posted.append)
        reply = TaskReport.make("t1", "done", base_seq=3, committed=True, changeset=_changeset(PartShape_bin=b"B1"))
        reader = threading.Thread(target=executor._post_reply, args=("t1", "w0", reply))
        reader.start()
        reader.join()
        self.assertEqual(self.part.queued, [(b"B1", True)])
        self.assertEqual(self.part.threads, [reader.ident])
        self.assertEqual(len(posted), 1)
        self.assertIn(reply.changeset_sha256, self.api._prepared)

    def test_a_discarded_result_releases_its_prepared_shapes(self):
        from foamcad.replica.messages import TaskResult
        from foamcad.sched.executors import ExecutorBase
        from foamcad.sched.scheduler import ExecutorReport
        data = _changeset(PartShape_bin=b"B1")
        self.api.prepare(data, "sha")
        executor = ExecutorBase(self.api)
        executor.master = types.SimpleNamespace(replicas={})
        executor.replica_name = lambda task: "w0"
        executor.discard(object(), ExecutorReport("done", changeset=TaskResult(3, data, "sha", 1, 0)))
        self.assertEqual(self.part.dropped, [(b"B1", True)])


class _NamingPart(_FakePart):
    """A Part with BUG-4511's `prefetchNaming` / `dropNamingPrefetch`."""

    def __init__(self):
        super().__init__()
        self.naming, self.naming_dropped = [], []

    def prefetchNaming(self, table, maps):
        self.naming.append((table, list(maps)))
        return len(self.naming)

    def dropNamingPrefetch(self, token):
        self.naming_dropped.append(token)


TABLE = b"StringTableStart v1 2\n1.0 Face\n"
MAP_A = b"BeginElementMap v1\n1 PostfixCount 0\n"
MAP_B = b"BeginElementMap v1\n2 PostfixCount 0\n"


class NamingPrefetchTests(unittest.TestCase):
    """BUG-4511: one string table and the maps written against it are queued with Part's naming threads."""

    def setUp(self):
        self.saved = sys.modules.get("Part")
        self.part = _NamingPart()
        sys.modules["Part"] = self.part
        self.api = FoamAppApi(types.SimpleNamespace(ChangeSetConflict=_Conflict))

    def tearDown(self):
        if self.saved is None:
            sys.modules.pop("Part", None)
        else:
            sys.modules["Part"] = self.saved

    def test_one_table_queues_it_with_every_map_and_the_apply_drops_the_token(self):
        data = _changeset(CutShape_bin=b"B1", CutShape_Table_txt=TABLE, CutShape_Map_txt=MAP_A,
                          FuseShape_Map_txt=MAP_B, Notes_txt=b"plain text")
        self.assertEqual(self.api.prepare(data, "k"), 2)
        self.assertEqual(self.part.naming, [(TABLE, [MAP_A, MAP_B])])
        self.assertEqual(self.part.queued, [(b"B1", True)])
        self.api.apply(_Doc(self.part), data, strict=False, record=True, adopt_seq=False, prepared="k")
        self.assertEqual(self.part.naming_dropped, [1])
        self.assertEqual(self.part.dropped, [(b"B1", True)])

    def test_two_tables_leave_the_maps_to_the_apply(self):
        data = _changeset(CutShape_Table_txt=TABLE, CutShape_Map_txt=MAP_A, FuseShape_Table_txt=TABLE + b"2.0 Edge\n",
                          FuseShape_Map_txt=MAP_B)
        self.assertEqual(self.api.prepare(data, "k"), 0)
        self.assertEqual(self.part.naming, [])

    def test_a_table_without_maps_is_not_queued(self):
        self.assertEqual(self.api.prepare(_changeset(CutShape_Table_txt=TABLE), "k"), 0)
        self.assertEqual(self.part.naming, [])

    def test_a_refused_apply_drops_the_token(self):
        data = _changeset(CutShape_Table_txt=TABLE, CutShape_Map_txt=MAP_A)
        self.api.prepare(data, "k")
        with self.assertRaises(ApiConflict):
            self.api.apply(_Doc(self.part, fail=True), data, strict=False, record=True, adopt_seq=False,
                           prepared="k")
        self.assertEqual(self.part.naming_dropped, [1])

    def test_a_build_without_prefetch_naming_reads_no_text_entries(self):
        sys.modules["Part"] = part = _FakePart()
        data = _changeset(CutShape_bin=b"B1", CutShape_Table_txt=TABLE, CutShape_Map_txt=MAP_A)
        self.assertEqual(self.api.prepare(data, "k"), 1)
        self.assertEqual(part.queued, [(b"B1", True)])


if __name__ == "__main__":
    unittest.main()
