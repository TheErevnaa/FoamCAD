# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4773: which documents that link to other files workers may stand for, and the copies made for them."""
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.facade.envelope import ExecutionMode  # noqa: E402
from foamcad.replica import linked_files  # noqa: E402
from foamcad.sched import scheduler as sched  # noqa: E402


class Doc(types.SimpleNamespace):
    def getDependentDocuments(self):  # noqa: N802 - FoamCAD's name
        return [*self.others, self]


def document(path, others=(), seq=0):
    return Doc(Name=path.stem, Label=path.stem, FileName=str(path), Uid="u-" + path.stem, ChangeSeq=seq,
               LastModifiedDate="2026-12-23", others=list(others))


class LinkedFilesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top, self.copies = Path(folder.name) / "user", str(Path(folder.name) / "copies")
        for name in ("asm/Asm.foamcad", "parts/Pin.foamcad"):
            (self.top / name).parent.mkdir(parents=True)
            (self.top / name).write_bytes(name.encode())
        self.pin = document(self.top / "parts/Pin.foamcad")
        self.asm = document(self.top / "asm/Asm.foamcad", [self.pin])
        self.linked = linked_files.LinkedFiles(self.asm, self.copies)
        self.addCleanup(self.linked.close)

    def ready(self):
        done = threading.Event()
        self.linked.done = done.set
        self.assertEqual(self.linked.state(), ("copying", ""))
        self.assertTrue(done.wait(20))
        return self.linked.state()

    def test_a_document_without_links_needs_no_copies(self):
        self.asm.others = []
        self.assertEqual(self.linked.state(), ("none", ""))
        self.assertFalse(os.path.exists(self.copies))

    def test_the_copies_lie_as_the_files_do(self):
        self.assertEqual(self.ready(), ("ready", ""))
        copy, name, uid, _date = self.linked.companions[0]
        self.assertEqual((name, uid), ("Pin", "u-Pin"))
        self.assertEqual(Path(copy).read_bytes(), b"parts/Pin.foamcad")
        self.assertEqual(os.path.relpath(copy, self.linked.folder), os.path.join("..", "parts", "Pin.foamcad"))
        self.assertNotIn(str(self.top), copy)

    def test_a_file_written_again_is_copied_again(self):
        self.ready()
        first = self.linked.companions[0][0]
        (self.top / "parts/Pin.foamcad").write_bytes(b"changed and longer than before")
        self.assertEqual(self.ready(), ("ready", ""))
        self.assertNotEqual(self.linked.companions[0][0], first)
        self.assertEqual(Path(self.linked.companions[0][0]).read_bytes(), b"changed and longer than before")

    def test_what_a_copy_cannot_stand_for_is_refused_with_the_reason(self):
        self.pin.ChangeSeq = 3
        self.assertEqual(self.linked.state(), ("refused", "'Pin' has changes that are not saved"))
        self.pin.ChangeSeq = 0
        self.pin.FileName = ""
        self.assertEqual(self.linked.state(), ("refused", "'Pin' is not saved yet"))
        self.asm.FileName = ""
        self.assertEqual(self.linked.state(), ("refused", "it is not saved yet"))

    def test_large_files_are_not_copied(self):
        most, linked_files.MOST_BYTES = linked_files.MOST_BYTES, 4
        self.addCleanup(setattr, linked_files, "MOST_BYTES", most)
        self.assertEqual(self.linked.state()[0], "refused")
        self.assertFalse(os.path.exists(self.copies))

    def test_a_refused_copy_stays_refused_until_a_file_changes(self):
        self.ready()
        self.linked.refuse()
        self.assertEqual(self.linked.state()[0], "refused")
        (self.top / "parts/Pin.foamcad").write_bytes(b"another one")
        self.assertEqual(self.ready(), ("ready", ""))


class RoutingTests(unittest.TestCase):
    """A document that links out: routed while the executor holds good copies, else pinned and told once."""

    def setUp(self):
        self.state, self.told = ("ready", ""), []
        s = self.s = object.__new__(sched.Scheduler)
        s._is_instant = lambda _id: False
        other = types.SimpleNamespace(Name="Pin")
        bound = types.SimpleNamespace(Name="Asm", getDependentDocuments=lambda: [other])
        s.facade = types.SimpleNamespace(document=bound)
        s.executor = types.SimpleNamespace(link_state=lambda: self.state)
        s.notice = self.told.append

    def classify(self, cid="DIRECT.MOVE.BODY", **params):
        return self.s.classify(types.SimpleNamespace(command_id=cid, mode=ExecutionMode.EXECUTE, params=params))

    def test_good_copies_route(self):
        self.assertEqual(self.classify(base="B1"), "routed")
        self.assertEqual(self.told, [])

    def test_copies_under_way_route_and_wait(self):
        self.state = ("copying", "")
        self.assertEqual(self.classify(base="B1"), "routed")

    def test_refused_copies_pin_and_the_reason_is_told_once(self):
        self.state = ("refused", "'Pin' has changes that are not saved")
        self.assertEqual([self.classify(base="B1") for _ in range(3)], ["pinned"] * 3)
        self.assertEqual(self.told, ["'Pin' has changes that are not saved"])

    def test_a_command_that_names_the_other_document_is_pinned(self):
        self.assertEqual(self.classify("CAD.ASSEMBLY.INSERT", source="PinBody", source_document="Pin"), "pinned")

    def test_a_linked_file_waiting_for_a_rebuild_is_rebuilt_before_the_command(self):
        """BUG-5016: the worker found that the command rebuilds a linked file; run here, it did so inside its
        transaction, which left an undo step in that file."""
        from foamcad.facade.footprint import Footprint
        from test_sched_preview import _command, _Executor, _Journal

        done = []
        pin = types.SimpleNamespace(Name="Pin", mustExecute=lambda: True, recompute=lambda: done.append("Pin rebuilt"))
        links = []
        asm = types.SimpleNamespace(Name="Asm", getDependentDocuments=lambda: links)
        facade = types.SimpleNamespace(
            journal=_Journal(), head="r1", document=asm, scheduler=None, footprint=lambda _c: Footprint(writes=frozenset({"A"})),
            execute=lambda _c: done.append("command") or types.SimpleNamespace(status=types.SimpleNamespace(value="COMMITTED")))
        executor = _Executor()
        s = sched.Scheduler(facade, executor)
        receipt = s.submit(_command(op="CAD.DELETE", obj="A"))
        links.append(pin)
        s.on_report(executor.started[0].task_id, sched.ExecutorReport("linked", detail="the command changes a linked file"))
        self.assertEqual((receipt.outcome, done), ("COMMITTED", ["Pin rebuilt", "command"]))


if __name__ == "__main__":
    unittest.main()
