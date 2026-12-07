# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane B run 18, BUG-4443: the first of two quick Export PDF calls wrote no file (R27, ERE-3).

Not a product fault: R27's harness opened every export through ``find()``, which presses Esc before command search,
so the second export's opening cancelled the first while it still waited behind views drawing again. Esc on a pending
apply cancels it and says so (BUG-3769, owner D2); the R27 session log holds one such warning per missing file.
These contracts keep the two behaviours the row depends on: opening the tool again (a tool switch) leaves a waiting
export to finish, and an Esc that cancels one always reports it. The live replay of both orders is
``Test/p27s11b_r18_export_pair_check.py``. Plain CPython.
"""
from __future__ import annotations

import re
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_MODULE = Path(__file__).resolve().parents[1]


def _nested(text: str, name: str) -> str:
    start = text.index("    def %s(" % name)
    end = re.compile(r"\n    (def |[a-z_]+\.)").search(text, start + 10)
    return text[start:end.start() if end else len(text)]


class ExportPairBug4443(unittest.TestCase):
    def test_a_tool_switch_leaves_a_waiting_export_to_finish(self):
        self.assertEqual(options_host.leave_action("tool_switch", auto_apply=False, pending=False, in_flight=True),
                         "detach")
        self.assertTrue(options_host.keeps_commit_on_close("tool_switch", True))
        self.assertTrue(options_host.keeps_commit_on_close("done", True))

    def test_esc_cancels_a_waiting_export_and_says_so(self):
        self.assertTrue(options_host.escape_cancels_commit(True))
        text = options_host.cancelled_apply_text("Export Drawing PDF")
        self.assertIn("Export Drawing PDF", text)
        self.assertIn("nothing was applied", text)
        source = (_MODULE / "Gui" / "options_host.py").read_text(encoding="utf-8")
        close = _nested(source, "close_options")
        cancel = close.index("waiting.cancel()")
        self.assertIn("user_warning(cancelled_apply_text(shown_title))", close[cancel:cancel + 400])

    def test_live_check_replays_both_orders(self):
        text = (_MODULE / "Test" / "p27s11b_r18_export_pair_check.py").read_text(encoding="utf-8")
        self.assertIn("Key_Escape", text)
        self.assertIn("pair(\"s\", i, False)", text)
        self.assertIn("p27s11b_r18_export_pair_check.py", (_MODULE / "CMakeLists.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
