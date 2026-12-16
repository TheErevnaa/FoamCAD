# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 E0 finish, BUG-4705 and BUG-4713: the pure parts.

* D16 b for a panel that builds its own explanation label (``tool_guidance.set_note``): one line shown, the full
  text on hover, the full text shown with "Show tool guidance in panels" on; every such line is short.
* D16 a: the longer text of a ribbon control is what F1 shows (``command_help.own_text``).
* The purpose lines and the commands' prompts reach the translation catalogue.
* BUG-4705: what a form says once the model changed under it, and what it carries when it opens again.
* BUG-4713: a tool's warning raises no notification bubble while an Options panel is open; a bubble over the
  panel is found by rectangle overlap.

The live behaviour is ``Test/p34_e0_hover_gui_check.py``.
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
import unittest.mock
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
GUI = MODULE / "Gui"
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs

from Gui import tool_guidance as tg  # noqa: E402
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import options_host
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _function(path, name, **names):
    """One module-level function of a Gui file, compiled on its own (the file needs a GUI session to import)."""
    tree = ast.parse((MODULE / path).read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    scope = dict(names)
    exec(compile(ast.Module(body=[node], type_ignores=[]), path, "exec"), scope)  # noqa: S102 - our own source
    return scope[name]


class _Label:
    def __init__(self):
        self.text = self.tip = None

    def setText(self, text):
        self.text = text

    def setToolTip(self, tip):
        self.tip = tip


def note_lines():
    """``(where, line)`` of every ``tool_guidance.set_note(label, tr("line") ..., text)`` call under Gui/."""
    found = []
    for path in sorted(GUI.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "set_note" and len(node.args) > 1:
                for inner in ast.walk(node.args[1]):
                    if isinstance(inner, ast.Constant) and isinstance(inner.value, str) and inner.value:
                        found.append((f"Gui/{path.name}:{node.lineno}", inner.value))
    return found


class OwnLabelTests(unittest.TestCase):
    def test_line_is_shown_and_the_full_text_is_the_tip(self):
        label = _Label()
        with unittest.mock.patch.object(tg, "show_full_guidance", return_value=False):
            tg.set_note(label, "Type the radius.", "Type the radius. Enter takes what was <picked> before.")
        self.assertEqual(label.text, "Type the radius.")
        self.assertEqual(label.tip, "<p>Type the radius. Enter takes what was &lt;picked&gt; before.</p>")

    def test_setting_on_shows_the_full_text(self):
        label = _Label()
        with unittest.mock.patch.object(tg, "show_full_guidance", return_value=True):
            tg.set_note(label, "Type the radius.", "Type the radius. Enter takes what was picked before.")
        self.assertEqual((label.text, label.tip), ("Type the radius. Enter takes what was picked before.", ""))

    def test_no_line_leaves_the_text_as_it_is(self):
        label = _Label()
        with unittest.mock.patch.object(tg, "show_full_guidance", return_value=False):
            tg.set_note(label, "", "The link follows this file from now on.")
        self.assertEqual((label.text, label.tip), ("The link follows this file from now on.", ""))

    def test_a_panel_built_once_follows_the_setting_when_opened_again(self):
        label = _Label()  # BUG-4718
        with unittest.mock.patch.object(tg, "show_full_guidance", return_value=False):
            tg.set_note(label, "Preview first.", "Preview runs a dry run. Apply deletes.")
        with unittest.mock.patch.object(tg, "show_full_guidance", return_value=True):
            tg.renew_note(label)
        self.assertEqual((label.text, label.tip), ("Preview runs a dry run. Apply deletes.", ""))
        with unittest.mock.patch.object(tg, "show_full_guidance", return_value=False):
            tg.renew_note(label)
        self.assertEqual((label.text, label.tip), ("Preview first.", "<p>Preview runs a dry run. Apply deletes.</p>"))

    def test_every_own_label_line_is_short(self):
        lines = note_lines()
        self.assertGreaterEqual(len(lines), 20, "the panels with their own explanation label use set_note")
        long = [f"{where} ({tg.words(line)} words)" for where, line in lines if tg.words(line) > tg.PROMPT_MAX_WORDS]
        self.assertEqual(long, [])

    def test_warnings_stay_in_the_line(self):
        lines = dict((line, where) for where, line in note_lines())
        self.assertTrue(any("DELETES" in line for line in lines), "Defeature's Apply warning stays in view")
        self.assertTrue(any("real edit" in line and "view only" in line for line in lines),
                        "the Section panel still says which button edits the body")


class F1TextTests(unittest.TestCase):
    def test_a_ui_control_reads_the_ribbon_text_and_a_command_its_own_tip(self):
        from Gui import command_help, ribbon

        action = next(iter(ribbon.UI_TOOLTIPS))
        self.assertEqual(command_help.own_text(action, "ignored"), ribbon.UI_TOOLTIPS[action])
        self.assertEqual(command_help.own_text("FoamCAD_Pull", "Pull a face"), "Pull a face")


class CatalogueTests(unittest.TestCase):
    def test_purpose_lines_and_command_prompts_are_extracted(self):
        from Gui import i18n_extract

        messages = i18n_extract.collect_messages()
        missing = [line for line in tg.PURPOSE.values() if (i18n_extract.CONTEXT, line) not in messages]
        self.assertEqual(missing, [])
        self.assertIn("prompt", i18n_extract.COMMAND_TEXT)
        self.assertIn((i18n_extract.CONTEXT, "F1: more"), messages)

    def test_german_catalogue_has_the_purpose_lines(self):
        from Gui import i18n_extract

        have = i18n_extract.read_ts(i18n_extract.TRANSLATIONS / "FoamCAD_de.ts")
        untranslated = [line for line in tg.PURPOSE.values() if not have.get((i18n_extract.CONTEXT, line))]
        self.assertEqual(untranslated, [])


class StaleFormTests(unittest.TestCase):
    """BUG-4705."""

    def test_text_says_what_done_does(self):
        self.assertIn("Done applies these values to the model as it is now", options_host.stale_text(True))
        self.assertIn("Reopen this tool", options_host.stale_text(False))
        for rereads in (True, False):  # the D5 wording the checks look for
            self.assertIn("model changed", options_host.stale_text(rereads))

    def test_closing_text_names_the_tool(self):
        text = options_host.stale_closed_text("Projected View")
        self.assertTrue(text.startswith("Projected View closed"), text)
        self.assertIn("nothing was applied", text)

    def test_carry_key_is_per_tool_and_never_a_command_name(self):
        self.assertEqual(options_host.carry_key("DrawingProjectedView"), ("form", "DrawingProjectedView"))
        self.assertNotEqual(options_host.carry_key("A"), options_host.carry_key("B"))
        self.assertNotEqual(options_host.carry_key("FoamCAD_Pull"), "FoamCAD_Pull")

    def test_drawing_panels_name_their_command(self):
        tree = ast.parse((GUI / "drawing_panels.py").read_text(encoding="utf-8"))
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "reread_command")
        node.body = [n for n in node.body if not isinstance(n, ast.ImportFrom)]
        scope = {"COMMANDS": {"FoamCAD_DrawingProjectedView": object}}
        exec(compile(ast.Module(body=[node], type_ignores=[]), "drawing_panels.py", "exec"), scope)  # noqa: S102
        self.assertEqual(scope["reread_command"]("DrawingProjectedView"), "FoamCAD_DrawingProjectedView")
        self.assertEqual(scope["reread_command"]("DrawingSheet"), "")
        self.assertEqual(scope["reread_command"](None), "")

    def test_done_on_a_changed_model_is_answered_before_the_gate(self):
        source = (GUI / "options_host.py").read_text(encoding="utf-8")
        moved = source.index("if after is None and model_moved():")
        self.assertLess(moved, source.index("allowed, reason = lifecycle.commit_gate(", moved - 1))
        self.assertGreater(moved, source.index("def apply_values"))
        self.assertIn("QtCore.QTimer.singleShot(0, apply_on_current_model)", source)


class BubbleTests(unittest.TestCase):
    """BUG-4713."""

    def test_a_tool_warning_raises_no_bubble_while_a_panel_is_open(self):
        writer = _function("Gui/statusbar.py", "console_writer")
        self.assertEqual(writer("warning", False), "PrintWarning")
        self.assertEqual(writer("error", False), "PrintError")
        self.assertEqual(writer("warning", True), "PrintDeveloperWarning")
        self.assertEqual(writer("error", True), "PrintDeveloperError")

    def test_user_warning_and_user_error_go_through_it(self):
        tree = ast.parse((GUI / "statusbar.py").read_text(encoding="utf-8"))
        for name, level in (("user_warning", "warning"), ("user_error", "error")):
            node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
            source = ast.unparse(node)
            self.assertIn(f"_console('{level}', text)", source)
            self.assertNotIn("Console.Print", source)

    def test_overlap(self):
        overlap = options_host.rects_overlap
        panel = (600, 100, 300, 500)
        self.assertTrue(overlap((500, 560, 380, 60), panel), "a bubble over the panel's bottom edge")
        self.assertFalse(overlap((100, 560, 380, 60), panel), "a bubble left of the panel")
        self.assertFalse(overlap((600, 600, 300, 60), panel), "a bubble that only touches the panel's edge")
        self.assertFalse(overlap((650, 200, 0, 0), panel), "a hidden bubble has no area")

    def test_a_bubble_over_the_panel_goes_beside_it(self):
        # leftovers item 2: moved as it is shown, so no press on Done ever lands on it
        place, gap = options_host.bubble_place, options_host.BUBBLE_GAP
        window, screen = (0, 0, 900, 700), (0, 0, 1920, 1080)
        panel = (600, 100, 300, 500)
        self.assertEqual(place((500, 560, 380, 60), panel, (window, screen)), (600 - 380 - gap, 560))
        # no room beside the panel inside the narrow window: above it; with the window full of panel, on the screen
        self.assertEqual(place((100, 560, 700, 60), panel, (window, screen)), (100, 100 - 60 - gap))
        self.assertEqual(place((100, 560, 700, 60), (0, 0, 900, 700), (window, screen)), (900 + gap, 560))
        # a panel as wide as the area: above it, else below it
        self.assertEqual(place((100, 150, 400, 60), (0, 100, 900, 500), (window,)), (100, 100 - 60 - gap))
        self.assertEqual(place((100, 150, 400, 60), (0, 0, 900, 500), (window,)), (100, 500 + gap))
        self.assertIsNone(place((100, 150, 400, 60), (0, 0, 900, 700), (window,)), "no room: it is put away")
        for box, areas in (((500, 560, 380, 60), (window, screen)), ((100, 560, 700, 60), (window, screen))):
            spot = place(box, panel, areas)
            self.assertFalse(options_host.rects_overlap(spot + box[2:], panel))

    def test_the_bubble_is_caught_as_it_is_shown(self):
        source = (GUI / "options_host.py").read_text(encoding="utf-8")
        watch = source[source.index("def _watch_bubble"):source.index("def _run_opening")]
        self.assertIn("(QtCore.QEvent.Show, QtCore.QEvent.Move, QtCore.QEvent.Resize)", watch)
        self.assertIn("hide=not shown", watch)  # a window hidden inside its own show event stays on screen
        opened = source[source.index("context_timer.timeout.connect(check_context)"):]
        self.assertIn("_watch_bubble()", opened[:200])

    def test_the_panel_puts_a_bubble_over_it_away(self):
        source = (GUI / "options_host.py").read_text(encoding="utf-8")
        self.assertEqual(options_host.BUBBLE_NAME, "NotificationBox_label")
        self.assertIn("_keep_bubble_off(dock)", source[source.index("def check_context"):])


class GermanTexts(unittest.TestCase):
    """BUG-4720: the Ribbon tabs page lines and the F1 box's long text and parameter lines are translated."""

    def test_the_tab_lines_and_help_parameters_are_in_the_german_catalogue(self):
        from Gui import command_help, i18n, i18n_extract
        from Gui import ribbon_tabs_page as rtp

        have = i18n_extract.read_ts(i18n.TRANSLATIONS / "FoamCAD_de.ts")
        texts = [text for pair in (*rtp.TAB_LINES.values(), rtp.EXTENSION_LINE) for text in pair]
        self.assertEqual(len(rtp.TAB_LINES), 17)
        rows = command_help.shown_parameters("CAD.MATERIAL.SET") + command_help.shown_parameters("PUB.IFC_IMPORT")
        self.assertTrue(rows)
        texts += [row["description"] for row in rows]
        for text in texts:
            german = have.get((i18n_extract.CONTEXT, text))
            self.assertTrue(german and german != text, text)

    def test_the_help_box_translates_its_long_text_and_parameter_lines(self):
        from Gui import command_help

        with unittest.mock.patch.object(command_help, "tr", lambda text: "<%s>" % text):
            entry = command_help.help_for("FoamCAD_MaterialAssign", command_help.own_text(
                "FoamCAD_MaterialAssign", "The long text"))
            text = command_help.format_text(entry)
        self.assertIn("<The long text>", text)
        self.assertIn("<Assign Material>  (<Material> > <Assign>)", text)
        for row in command_help.shown_parameters("CAD.MATERIAL.SET"):
            self.assertIn("  %s: <%s>" % (row["name"], row["description"]), text)


if __name__ == "__main__":
    unittest.main()
