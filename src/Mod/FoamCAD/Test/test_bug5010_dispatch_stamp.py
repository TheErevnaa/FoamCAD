# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5010: a routed command expects the revision its worker is sent.

A sketch closed by the native Sketcher is recorded as a revision of its own a moment later. A command submitted
in between (Hold Rebuild's release) was stamped with the older head when it was started, and its request, built
once the change set was written, carried the newer one: the worker refused it ("revision conflict") and the model
stayed as it was. Plain CPython, no FoamApp.
"""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from foamcad.facade import Actor, Command, Source  # noqa: E402
from foamcad.facade import result_codec as rc  # noqa: E402
from foamcad.sched import executors, state_mirror  # noqa: E402
from foamcad.sched.scheduler import Scheduler  # noqa: E402
from foamcad.semantic.ids import new_revision_id  # noqa: E402


class DispatchStampTests(unittest.TestCase):
    def setUp(self):
        self.old, self.new = new_revision_id(), new_revision_id()
        facade = types.SimpleNamespace(document=types.SimpleNamespace(Name="D"), head=self.old)
        self.facade = facade
        self.ex = object.__new__(executors.ExecutorBase)
        self.ex.api = types.SimpleNamespace(doc_uuid=lambda _doc: "u")
        self.ex.scheduler = types.SimpleNamespace(facade=facade)
        self.ex.scheduler._stamped = types.MethodType(Scheduler._stamped, self.ex.scheduler)
        patch = mock.patch.object(state_mirror, "export_state", lambda f: {"head": str(f.head)})
        patch.start()
        self.addCleanup(patch.stop)

    def request(self, **extra):
        command = Command(command_id="DOC.RECOMPUTE", actor=Actor.USER, source=Source.GUI,
                          expected_revision=self.old, idempotency_key="k-5010", params={})
        task = types.SimpleNamespace(task_id="t1", command=command, kind="routed", base_seq=None, extra=extra)
        self.facade.head = self.new      # the native edit is recorded while the change set is being written
        body = self.ex.make_request(task, types.SimpleNamespace(to_seq=7), 1).body
        return str(rc.decode_command(body["command"], b"").expected_revision), body["state"]["head"]

    def test_the_command_expects_the_head_the_worker_is_sent(self):
        self.assertEqual(self.request(), (str(self.new), str(self.new)))

    def test_an_agents_own_expected_revision_is_kept(self):
        """An agent asked for this revision: a model that moved on is a conflict it must hear of."""
        self.assertEqual(self.request(rebase=False), (str(self.old), str(self.new)))


if __name__ == "__main__":
    unittest.main()
