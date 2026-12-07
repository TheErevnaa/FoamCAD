# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3600: an MCP query right after a tool panel's Done read the revision before it.

Done applies in the background (the window's job lane); the query read the committed document at once and saw the
old model until the job was adopted 6-8 s later. A query now waits for the window's own running and queued commands
on the document (`SessionService.pending_work`, set by the GUI host), up to `query_settle_s`.
"""

from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.session import SessionService  # noqa: E402


def _service(pending, settle_s=5.0):
    service = object.__new__(SessionService)  # only the settle loop is exercised
    service.pending_work = pending
    service.query_settle_s = settle_s
    return service


class QuerySettlesGuiJobs(unittest.TestCase):
    def test_the_query_waits_until_the_jobs_are_applied(self):
        left = [3]

        def pending():
            left[0] = max(0, left[0] - 1)
            return left[0]

        self.assertEqual(_service(pending)._settle_pending_work(), 0)
        self.assertEqual(left[0], 0)

    def test_a_job_still_running_after_the_limit_is_reported(self):
        self.assertEqual(_service(lambda: 2, settle_s=0.0)._settle_pending_work(), 2)

    def test_headless_never_waits(self):
        self.assertEqual(_service(None)._settle_pending_work(), 0)

    def test_the_query_settles_before_it_reads(self):
        source = inspect.getsource(SessionService.query)
        self.assertLess(source.index("self._settle_pending_work()"), source.index("self._on_owner(callback)"))
        self.assertIn('answer["pending_jobs"] = pending', source)


if __name__ == "__main__":
    unittest.main()
