# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2540: a cancel of a scheduled request reaches its command's CancellationToken at once, from the caller's
thread, even while the owner thread is busy (adopting the worker's result), so the adopt can see it before the
result commits. Fakes only (test_agent_submit's harness); plain CPython."""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_agent_submit import Harness, request  # noqa: E402


class CancelTokenTests(Harness):
    def test_cancel_sets_the_token_while_the_owner_is_busy(self):
        box, done = self.in_thread(lambda: self.service.execute_command(request()))
        receipt = self.wait_submitted()
        token = receipt.command.cancellation_token
        busy, release = threading.Event(), threading.Event()
        self.owner.jobs.put((lambda: (busy.set(), release.wait(10)), [], threading.Event()))  # owner adopting
        self.assertTrue(busy.wait(5))
        seen = []
        canceller = threading.Thread(target=lambda: seen.append(self.service.cancel(request().request_id)),
                                     daemon=True)
        canceller.start()
        end = threading.Event()
        for _ in range(200):
            if token.is_cancelled:
                break
            end.wait(0.01)
        self.assertTrue(token.is_cancelled, "the token is set before the owner thread is free")
        self.assertFalse(receipt.done, "the receipt itself is cancelled on the owner thread, later")
        release.set()
        canceller.join(10)
        self.assertTrue(done.wait(5))
        self.assertEqual((box[0].status, seen[0]["cancel_requested"]), ("CANCELLED", True))


if __name__ == "__main__":
    unittest.main()
