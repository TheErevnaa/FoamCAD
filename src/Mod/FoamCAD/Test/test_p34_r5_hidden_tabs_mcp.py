# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 R5, rule H1: tab visibility is a GUI setting that the MCP and facade code never reads.

``Test/test_layering.py`` already keeps ``foamcad/`` from importing the Gui side. This adds the part it does not
cover: no module of ``foamcad/``, of ``Host/`` (the MCP launcher and supervisor) or of the GUI's agent bridge
(``Gui/agent_*.py``, the session the MCP server drives in a window) names the tab settings or the functions that
compute which tabs show. The runtime half is ``Test/p34_r5_hidden_tabs_mcp_check.py``.

Runs without FoamCAD.
"""
from __future__ import annotations

import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
#: The settings the Ribbon tabs page and More tools write, and the code that turns them into shown tabs.
TAB_STATE = ("ShownTabs", "PinnedTabs", "HiddenGroups", "DEFAULT_HIDDEN_TABS", "visible_tab_labels",
             "layout_context", "ribbon_tabs_page", "isTabVisible", "setTabVisible")


def _mcp_side():
    files = [*(_MODULE / "foamcad").rglob("*.py"), *(_MODULE / "Host").rglob("*.py"),
             *(_MODULE / "Gui").glob("agent_*.py")]
    return sorted(files)


def _named(path):
    text = path.read_text(encoding="utf-8")
    return [word for word in TAB_STATE if word in text]


class TestTabStateStaysInTheGui(unittest.TestCase):
    def test_the_scan_covers_the_mcp_and_facade_modules(self):
        names = {path.relative_to(_MODULE).as_posix() for path in _mcp_side()}
        for wanted in ("foamcad/agent/mcp.py", "foamcad/facade/dispatch.py", "Host/mcp_entry.py",
                       "Gui/agent_session.py"):
            self.assertIn(wanted, names)

    def test_the_scan_finds_tab_state_where_it_lives(self):
        found = _named(_MODULE / "Gui" / "layout_context.py")
        for word in ("ShownTabs", "PinnedTabs", "DEFAULT_HIDDEN_TABS", "visible_tab_labels"):
            self.assertIn(word, found)
        self.assertIn("ShownTabs", _named(_MODULE / "Gui" / "ribbon_tabs_page.py"))

    def test_no_mcp_or_facade_module_reads_tab_state(self):
        offenders = ["%s names %s" % (path.relative_to(_MODULE).as_posix(), ", ".join(words))
                     for path in _mcp_side() for words in [_named(path)] if words]
        self.assertEqual(offenders, [], "rule H1: hiding a tab is GUI only; MCP and facade code must not depend on "
                                        "which tabs show")


if __name__ == "__main__":
    unittest.main()
