# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4187 (PLAN-027 audit-8 CM1), lead ruling Q-A2 (b): Pull on an edge with Action = Chamfer and nothing typed
applied the 1 mm default on the first Enter and on a click outside. In a form that shows a value field, a changed
choice alone is not an edit (D5: Enter asks once, a click outside does nothing); a changed text field still is
(Stitch's name, BUG-3148), and a form without a value field takes any change.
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
    from Gui import options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

F = options_host.OptionField
PULL_EDGE = (F("distance", "Pull size", "length", 1.0), F("mode", "Action", "choice", "Edge round",
             ("Edge round", "Chamfer")), F("propagate", "Propagate", "bool", True), F("name", "Name", "text", ""))
SHOWN = {"distance", "mode", "propagate", "name"}


def click(fields, changed, shown):
    pending = options_host.has_pending_value(fields, changed, any_setting=True, shown=shown)
    return options_host.leave_action("empty_click", auto_apply=True, pending=pending)


class ChoiceAloneIsNotAnEdit(unittest.TestCase):
    def test_enter_asks_once_after_a_choice(self):
        touched = options_host.counts_as_edit(PULL_EDGE, {"mode"}, SHOWN)
        self.assertFalse(touched)
        self.assertTrue(options_host.enter_prompts(PULL_EDGE, SHOWN, touched=touched, primed=False))
        self.assertFalse(options_host.counts_as_edit(PULL_EDGE, {"mode", "propagate"}, SHOWN))

    def test_click_outside_after_a_choice_does_nothing(self):
        self.assertEqual(click(PULL_EDGE, {"mode"}, SHOWN), "none")

    def test_typed_value_or_text_is_still_an_edit(self):
        self.assertTrue(options_host.counts_as_edit(PULL_EDGE, {"mode", "distance"}, SHOWN))
        self.assertTrue(options_host.counts_as_edit(PULL_EDGE, {"name"}, SHOWN))
        self.assertEqual(click(PULL_EDGE, {"name"}, SHOWN), "commit")  # BUG-3148
        self.assertEqual(click(PULL_EDGE, {"distance"}, SHOWN), "commit")

    def test_form_without_a_shown_value_takes_the_choice(self):
        shown = SHOWN - {"distance"}
        self.assertTrue(options_host.counts_as_edit(PULL_EDGE, {"mode"}, shown))
        self.assertEqual(click(PULL_EDGE, {"mode"}, shown), "commit")

    def test_enter_and_click_use_the_rule(self):
        host = (Path(__file__).resolve().parents[1] / "Gui" / "options_host.py").read_text(encoding="utf-8")
        enter = host[host.index("    def enter_values():"):host.index("    def clear_field_error(")]
        self.assertIn("counts_as_edit(fields, (edited - kept_after_commit) | differ, shown)", enter)
        self.assertIn("shown=shown_fields() if any_setting else None", host)


if __name__ == "__main__":
    unittest.main()
