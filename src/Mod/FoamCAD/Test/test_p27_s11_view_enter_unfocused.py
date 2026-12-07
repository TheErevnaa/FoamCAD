# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4304 (lane A merge gate, p27_ax_rows BUG-4136 row): Pattern armed, K01 Face6 then Ctrl K02 Face3 opens the
many-body Pattern form (BUG-4243). Enter sent to the 3D view there committed nothing: the form gave its Count field
the focus when it opened, so the application key filter took the key for that field's and passed it on, and the
view does nothing with Enter. The one-body form has a preview and so an in-canvas handle, whose own view filter
caught the key; the many-body form has no preview and no handle. A key delivered to the view is now the view's:
Enter completes the armed tool (the form's Enter: it asks once, then applies), wherever the keyboard is.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_GUI = Path(__file__).resolve().parents[1] / "Gui"


class ViewEnterUnfocused(unittest.TestCase):
    def test_key_sent_to_the_view_with_the_focus_in_the_form_is_the_views(self):
        self.assertTrue(toolmode.sent_to_unfocused_view(True, False))
        # the armed filter then completes the tool (the form's Enter), not "pass" as for the form's field
        self.assertEqual(toolmode.armed_key_action("enter", focus="canvas", form=True), "complete")
        self.assertEqual(toolmode.armed_key_action("enter", focus="text", form=True), "pass")

    def test_other_receivers_keep_their_rules(self):
        self.assertFalse(toolmode.sent_to_unfocused_view(True, True))   # the view (or its pill) has the keyboard
        self.assertFalse(toolmode.sent_to_unfocused_view(False, False))  # a field of the form: its own Enter
        self.assertFalse(toolmode.sent_to_unfocused_view(False, True))

    def test_the_armed_filter_asks_it_before_the_focus_kind(self):
        source = (_GUI / "toolmode.py").read_text(encoding="utf-8").replace("\r\n", "\n")
        start = source.index("class ToolKeyFilter")
        body = source[start:source.index("event_dispatch.install", start)]
        check = body.index("if sent_to_unfocused_view(_in_viewport(watched), _in_viewport(focus)):\n"
                           '                kind = "canvas"')
        self.assertLess(check, body.index("elif isinstance(focus, text_types):"))


if __name__ == "__main__":
    unittest.main()
