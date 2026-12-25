# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-15-3: a supervised kernel child that is refused (another server owns its checkpoint folder) reports ready first.

`Supervisor._start` waits for the ready line before it reads the client. Without it the client gets no answer, and the
two processes do not end when the client closes. Run here without a FoamCAD kernel: the refusal is raised by hand.
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
CHILD = """
import os, sys, threading
watchdog = threading.Timer(60, os._exit, (9,))  # a child that hangs ends itself
watchdog.daemon = True
watchdog.start()
from foamcad.agent import mcp
from foamcad.agent.execution import HostLocked
def refused():
    raise HostLocked("the folder is in use")
mcp._service_from_arguments = refused
sys.argv = ["mcp_entry.py"] + %r
mcp.main()
"""
INIT = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"


def lines(*arguments):
    done = subprocess.run([sys.executable, "-c", CHILD % list(arguments)], input=INIT, capture_output=True, text=True,
                          encoding="utf-8", env={**os.environ, "PYTHONPATH": str(MODULE)})
    return [json.loads(line) for line in done.stdout.splitlines()]


class RefusedChild(unittest.TestCase):
    def test_a_supervised_child_reports_ready_before_the_refusal(self):
        got = lines("--recovery", "unused")
        self.assertIn("foamcad/ready", got[0])
        self.assertEqual(got[1]["error"]["message"], "the folder is in use")

    def test_without_a_supervisor_only_the_refusal_is_written(self):
        got = lines()
        self.assertEqual([row["id"] for row in got], [1])
        self.assertIn("in use", got[0]["error"]["message"])


if __name__ == "__main__":
    unittest.main()
