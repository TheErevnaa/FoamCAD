# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4311: GUI Python must not call QMdiSubWindow.mdiArea().

PySide re-parents the returned QMdiArea wrapper under the short-lived
sub-window wrapper; a later garbage collection then deleted the main window's
C++ QMdiArea and the next window add or overlay timer crashed. input_tools'
_in_front ran it on every MCP input call. Walk parentWidget() instead.
"""
import re
import unittest
from pathlib import Path

GUI = Path(__file__).resolve().parents[1] / "Gui"


class NoMdiAreaCall(unittest.TestCase):
    def test_no_mdiarea_call_in_gui(self):
        hits = []
        for path in sorted(GUI.rglob("*.py")):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0]
                if re.search(r"\.mdiArea\(\)", code):
                    hits.append(f"{path.name}:{n}: {line.strip()}")
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
