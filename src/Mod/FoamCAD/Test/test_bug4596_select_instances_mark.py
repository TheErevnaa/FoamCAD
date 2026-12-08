# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4596: Select All Instances with a tool open.

With Combine open and its Tool body cleared, Select All Instances selected Pull and HousingLink, and the form's
unarmed-pick rule (BUG-2448) took HousingLink into Tool body and put the form's own target back. Select All has
selected inside `command_selection` since BUG-2596, so the rule leaves its selection alone; Select All Instances
did not. It now marks what it selects too.
"""

import contextlib
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_display_commands as tdc  # noqa: E402

setUpModule, tearDownModule = tdc._STUBS.install, tdc._STUBS.remove
display = tdc.display


class SelectAllInstancesMark(unittest.TestCase):
    def test_the_instances_are_selected_inside_the_command_mark(self):
        from Gui import options_host

        log = []

        @contextlib.contextmanager
        def marked():
            log.append("enter")
            yield
            log.append("exit")

        rows = [{"object": "Pull", "top": "Pull", "subname": ""},
                {"object": "HousingLink", "top": "AuditAssembly", "subname": "HousingLink."}]
        with tdc._Env(tdc._Obj("Pull")) as env, patch("foamcad.cad.instances.instances", lambda doc, obj: rows), \
                patch.object(display, "user_message", lambda *_: None), \
                patch.object(options_host, "command_selection", marked):
            env.gui.Selection.clearSelection = lambda: log.append("clear")
            env.gui.Selection.addSelection = lambda *args: log.append(args[1])
            display.SelectAllInstances().Activated()
        self.assertEqual(log, ["enter", "clear", "Pull", "AuditAssembly", "exit"])


if __name__ == "__main__":
    unittest.main()
