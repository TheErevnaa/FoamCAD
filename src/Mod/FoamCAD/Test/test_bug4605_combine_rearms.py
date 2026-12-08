# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4605 (plain CPython): the Combine prompt after a Refine fallback.

Combine > Intersect with Refine on the BUG-219 loft committed the unrefined result with the warning "merged
freeform faces ...". The kept-open tool (2B.4) then re-ran Combine on the one result body; Combine takes a base and
a tool body, so it refused with "Intersect: select the base body, then the tool body (1 selected)", an error notice
that replaced the commit's warning in the prompt zone and its last-notice tooltip. Combine consumes both operands
into a new body, as Mirror and Pattern make one (BUG-3719), so after a commit it goes back to targeting for the next
pick instead: the warning stays the last notice and the targeting panel carries the commit's report."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import options_host
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class CombineRearms(unittest.TestCase):
    def test_the_combine_panel_is_tool_combine(self):
        source = _MODULE.joinpath("Gui", "commands_direct.py").read_text(encoding="utf-8")
        body = source[source.index("def _activate_combine("):source.index("class CombineMerge(")]
        self.assertIn('show_options(\n        "Combine",', body)

    def test_combine_does_not_reopen_on_its_one_result_body(self):
        self.assertFalse(options_host.stays_on_result("Combine"))

    def test_other_tools_still_reopen_on_their_result(self):
        for tool in ("Pull", "Move", ""):
            self.assertTrue(options_host.stays_on_result(tool), tool)


if __name__ == "__main__":
    unittest.main()
