# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 E0 (D16): tool explanations live in hover tips; a panel shows one prompt line.

Plain CPython, no Qt. Four parts:

(a) the ``panel_text`` rules, the tips and the setting;
(b) word limits of what is written;
(c) a source scan: every ``show_options(..., instructions=...)`` call (and every call of a function that hands
    ``instructions`` on to it) whose literal instruction text is longer than ``PROMPT_MAX_WORDS`` words also gives
    ``prompt=``, and every ``prompt=`` literal is one line of at most that;
(d) every command of ``ribbon_spec.iter_buttons()`` has a purpose line.

Parts (c) and (d) are complete only on the merged tree: lane H1 wrote the mechanism, lanes H2 and H3 the prompts
and the purpose lines. ``EXPECT_COMPLETE`` says the tree is expected to be complete; with it True, (c) and (d) fail
and list what is missing. Set it False only to see (a) and (b) alone on a lane branch: (c) and (d) are then reported
as skipped, with the count of what is missing, never as passed.
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from Gui import tool_guidance as tg  # noqa: E402
from Gui.ribbon_spec import iter_buttons  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

#: The merged tree (H1 + H2 + H3) is expected to pass parts (c) and (d).
EXPECT_COMPLETE = True

GUI = MODULE / "Gui"
LONG = "Pick the base body, then the tool body. The tool body is removed unless Keep tool is ticked, and so on."


def _literal(node) -> str | None:
    """The literal text of an ``instructions=`` / ``prompt=`` expression: its string constants joined (a
    ``tr("...")`` call, "a" + "b", "..." % x, "...".format(x)); the longer branch of ``a if c else b``.
    None when the expression holds no string constant (a variable), so its length cannot be read here."""
    if isinstance(node, ast.IfExp):
        branches = [text for text in (_literal(node.body), _literal(node.orelse)) if text is not None]
        return max(branches, key=tg.words) if branches else None
    parts = [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    return " ".join(parts) if parts else None


#: Functions with an ``instructions`` parameter that are not panels: the status line and the text rules themselves.
NOT_PANELS = frozenset({"set_tool_context", "panel_text", "header_tip", "_heading_tip"})


def _trees():
    return [(path, ast.parse(path.read_text(encoding="utf-8"))) for path in sorted(GUI.glob("*.py"))]


def panel_functions(trees) -> dict:
    """``show_options`` and every function under Gui/ that takes ``instructions`` and hands it on (the drawing
    panels' ``_panel``, ``_show_picked_defeature``...): name -> the positions of its ``instructions`` and
    ``prompt`` parameters (None when it has no such parameter, or it is keyword-only; ``self`` not counted)."""
    found = {}
    for _path, tree in trees:
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name in NOT_PANELS:
                continue
            positional = [arg.arg for arg in node.args.posonlyargs + node.args.args if arg.arg not in ("self", "cls")]
            names = positional + [arg.arg for arg in node.args.kwonlyargs]
            if "instructions" in names:
                found[node.name] = tuple(positional.index(name) if name in positional else None
                                         for name in ("instructions", "prompt"))
    return found


def scan_call_sites():
    """Every call under Gui/ of ``show_options`` or of a function that hands ``instructions`` on to it, that
    gives instructions or a prompt (by keyword or by position):
    ``(where, instructions literal or None, has instructions, prompt literal or None, has prompt)``."""
    trees = _trees()
    functions = panel_functions(trees)
    sites = []
    for path, tree in trees:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name not in functions or any(isinstance(arg, ast.Starred) for arg in node.args):
                continue
            given = {keyword.arg: keyword.value for keyword in node.keywords if keyword.arg}
            for key, index in zip(("instructions", "prompt"), functions[name]):
                if key not in given and index is not None and index < len(node.args):
                    given[key] = node.args[index]
            if "instructions" not in given and "prompt" not in given:
                continue
            sites.append((f"Gui/{path.name}:{node.lineno}",
                          _literal(given["instructions"]) if "instructions" in given else None,
                          "instructions" in given,
                          _literal(given["prompt"]) if "prompt" in given else None,
                          "prompt" in given))
    return sites


def missing_prompts():
    return [where for where, text, _has, _prompt, has_prompt in scan_call_sites()
            if text is not None and tg.words(text) > tg.PROMPT_MAX_WORDS and not has_prompt]


def unreadable_sites():
    """Call sites whose instruction text is not a literal and that give no prompt: not checked by (c)."""
    return [where for where, text, has, _prompt, has_prompt in scan_call_sites()
            if has and text is None and not has_prompt]


def ribbon_commands():
    return sorted({button.action for _tab, _group, button in iter_buttons() if button.action})


def missing_purposes():
    return [command for command in ribbon_commands() if not tg.purpose(command).strip()]


class PanelTextTests(unittest.TestCase):
    """(a) what the panel shows and what moves to the hover tip."""

    def test_prompt_is_shown_and_the_instructions_become_the_tip(self):
        self.assertEqual(tg.panel_text(LONG, "Pick the base body.", full=False), ("Pick the base body.", LONG))

    def test_setting_on_shows_the_full_text_and_no_tip(self):
        self.assertEqual(tg.panel_text(LONG, "Pick the base body.", full=True), (LONG, ""))

    def test_without_a_prompt_the_panel_is_as_before(self):
        self.assertEqual(tg.panel_text(LONG, "", full=False), (LONG, ""))
        self.assertEqual(tg.panel_text(LONG, "", full=True), (LONG, ""))

    def test_prompt_equal_to_the_instructions_has_no_tip(self):
        self.assertEqual(tg.panel_text("Pick a face.", "Pick a face.", full=False), ("Pick a face.", ""))

    def test_prompt_alone_is_shown(self):
        self.assertEqual(tg.panel_text("", "Pick a face.", full=False), ("Pick a face.", ""))
        self.assertEqual(tg.panel_text(None, None, full=False), ("", ""))

    def test_setting_is_off_by_default_and_read_from_the_foamcad_group(self):
        asked = []

        class Params:
            def GetBool(self, key, default):  # noqa: N802 - host API
                asked.append((key, default))
                return default

        app = types.SimpleNamespace(ParamGet=lambda group: asked.append(group) or Params())
        with patch_modules({"FoamApp": app}):
            self.assertFalse(tg.show_full_guidance())
        self.assertEqual(asked, ["User parameter:BaseApp/Preferences/Mod/FoamCAD", ("ShowToolGuidance", False)])

    def test_setting_on_is_followed(self):
        app = types.SimpleNamespace(ParamGet=lambda _group: types.SimpleNamespace(GetBool=lambda _k, _d: True))
        with patch_modules({"FoamApp": app}):
            self.assertEqual(tg.panel_text(LONG, "Pick the base body."), (LONG, ""))

    def test_preferences_page_has_the_tick_box_off_by_default(self):
        tree = ast.parse((GUI / "preferences_page.py").read_text(encoding="utf-8"))
        settings = next(node.value for node in ast.walk(tree) if isinstance(node, ast.Assign)
                        and any(getattr(target, "id", "") == "SETTINGS" for target in node.targets))
        rows = [[ast.literal_eval(row.elts[i]) for i in (0, 1, 2, 4, 5)] for row in settings.elts
                if getattr(row.elts[1], "value", None) == tg.PREF_KEY and getattr(row.elts[3], "id", "") == "bool"]
        self.assertEqual(len(rows), 1, "one bool row for ShowToolGuidance in preferences_page.SETTINGS")
        group, _key, label, default, tip = rows[0]
        self.assertEqual((group, label, default), ("", "Show tool guidance in panels", False))
        self.assertTrue(tip.strip() and "\n" not in tip, "a one-line hover explanation")
        self.assertEqual(tg.PREF_GROUP, "User parameter:BaseApp/Preferences/Mod/FoamCAD")


class TipTests(unittest.TestCase):
    """(a) the hover tips: the ribbon button's and the panel header's."""

    def test_ribbon_tip_has_name_line_shortcut_and_f1(self):
        tip = tg.ribbon_tip("Pull", "Moves the picked faces along their normal.", "P", "F1: more")
        self.assertTrue(tip.startswith("<p"))  # rich: Qt wraps it
        for part in ("<b>Pull</b> (P)", "Moves the picked faces along their normal.", "F1: more"):
            self.assertIn(part, tip)
        self.assertLess(tip.index("<b>Pull</b>"), tip.index("Moves the picked"))
        self.assertLess(tip.index("Moves the picked"), tip.index("F1: more"))

    def test_ribbon_tip_escapes_and_drops_a_line_that_only_repeats_the_name(self):
        tip = tg.ribbon_tip("Cut & Keep", "Cut & Keep", "", "F1: more")
        self.assertIn("<b>Cut &amp; Keep</b>", tip)
        self.assertEqual(tip.count("Cut &amp; Keep"), 1)
        self.assertNotIn("()", tip)

    def test_header_tip_is_purpose_then_instructions(self):
        tip = tg.header_tip("Joins or cuts bodies.", LONG, "F1: more")
        self.assertLess(tip.index("Joins or cuts bodies."), tip.index("Pick the base body"))
        self.assertTrue(tip.endswith("<p>F1: more</p>"))
        self.assertEqual(tip.count("<p>"), 3)

    def test_header_tip_says_one_line_once_and_nothing_for_nothing(self):
        self.assertEqual(tg.header_tip("Joins bodies.", "Joins bodies."), "<p>Joins bodies.</p>")
        self.assertEqual(tg.header_tip("", "", "F1: more"), "")  # no tip that only says F1
        self.assertEqual(tg.header_tip("", LONG).count("<p>"), 1)

    def test_tip_html_escapes_markup(self):
        self.assertEqual(tg.tip_html("a < b", "", "  c  "), "<p>a &lt; b</p><p>c</p>")


class HelpBoxTests(unittest.TestCase):
    """D16 a: the F1 box says the purpose line first, then the command's own text."""

    def test_purpose_comes_first(self):
        from Gui import command_help as ch

        with patch.dict(tg.PURPOSE, {"FoamCAD_Fillet": "Rounds the picked edges."}):
            entry = ch.help_for("FoamCAD_Fillet", tooltip="Round selected edges")
            lines = ch.format_text(entry).split("\n")
        self.assertEqual(entry["purpose"], "Rounds the picked edges.")
        self.assertEqual(lines[2], "Rounds the picked edges.")
        self.assertEqual(lines[4], "Round selected edges")

    def test_same_text_is_said_once_and_no_purpose_leaves_the_box_as_it_was(self):
        from Gui import command_help as ch

        with patch.dict(tg.PURPOSE, {"FoamCAD_Fillet": "Rounds the picked edges."}):
            text = ch.format_text(ch.help_for("FoamCAD_Fillet", tooltip="Rounds the picked edges."))
        self.assertEqual(text.count("Rounds the picked edges."), 1)
        with patch.dict(tg.PURPOSE, clear=True):
            entry = ch.help_for("FoamCAD_Fillet", tooltip="Round selected edges")
            self.assertEqual(entry["purpose"], "")
            self.assertEqual(ch.format_text(entry).split("\n")[2], "Round selected edges")


_STUBS = ModuleStubs({})
if "FoamApp" not in sys.modules:
    _app = types.ModuleType("FoamApp")
    _app.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None)
    _STUBS.stubs["FoamApp"] = _app
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")
with _STUBS:
    from Gui import ribbon  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

NATIVE = "<p style='white-space:pre; margin-bottom:0.5em;'><b>Box</b></p><p>Creates a box, the long way.</p>"


class RibbonTipTests(unittest.TestCase):
    """D16 a on the ribbon's tip path (``_rich_tip``, ``_own_tip``, ``_disabled_tip``)."""

    def setUp(self):
        ribbon._PURPOSE_TIPS.clear()
        info = {"toolTip": "Creates a box, the long way.", "shortcut": "B"}
        gui = types.SimpleNamespace(Command=types.SimpleNamespace(
            get=lambda _name: types.SimpleNamespace(getInfo=lambda: dict(info))))
        patcher = patch.object(ribbon, "FoamGui", gui)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(ribbon._PURPOSE_TIPS.clear)

    def test_purpose_line_replaces_the_command_text(self):
        with patch.dict(tg.PURPOSE, {"Part_Box": "Makes a box."}):
            tip = ribbon._rich_tip("Part_Box", "Box")
        self.assertIn("<b>Box</b> (B)", tip)
        self.assertIn("<p>Makes a box.</p>", tip)
        self.assertIn("<p>F1: more</p>", tip)
        self.assertNotIn("the long way", tip)

    def test_without_a_purpose_the_command_text_is_the_fallback(self):
        with patch.dict(tg.PURPOSE, clear=True):
            tip = ribbon._rich_tip("Part_Box", "Box")
        self.assertIn("<p>Creates a box, the long way.</p>", tip)
        self.assertIn("<p>F1: more</p>", tip)

    def test_native_action_tip_gets_the_purpose_or_keeps_its_own_text(self):
        with patch.dict(tg.PURPOSE, {"Part_Box": "Makes a box."}):
            tip = ribbon._own_tip("Part_Box", "Box", NATIVE)
            self.assertIn("<p>Makes a box.</p>", tip)
            self.assertNotIn("the long way", tip)
        ribbon._PURPOSE_TIPS.clear()
        with patch.dict(tg.PURPOSE, clear=True):
            self.assertEqual(ribbon._own_tip("Part_Box", "Box", NATIVE), NATIVE + "<p>F1: more</p>")
            self.assertEqual(ribbon._own_tip("Part_Box", "Box", ""), "Box")  # a bare name stays a bare name

    def test_extension_command_keeps_its_tip_without_the_f1_line(self):
        with patch.dict(tg.PURPOSE, clear=True), patch.object(ribbon, "_EXTENSION_COMMANDS", {"Ext_Tool"}):
            self.assertEqual(ribbon._own_tip("Ext_Tool", "Tool", NATIVE), NATIVE)
            self.assertNotIn("F1", ribbon._rich_tip("Ext_Tool", "Tool"))

    def test_disabled_button_still_says_why(self):
        with patch.dict(tg.PURPOSE, {"Part_Box": "Makes a box."}), \
                patch.object(ribbon, "_unavailable_reason", return_value="open a document first"):
            tip = ribbon._disabled_tip("Part_Box", "Box", ribbon._own_tip("Part_Box", "Box", NATIVE))
        self.assertIn("<p>Makes a box.</p>", tip)
        self.assertIn("Unavailable: open a document first", tip)


class WordLimitTests(unittest.TestCase):
    """(b) what is written so far keeps to the limits."""

    def test_limits(self):
        self.assertEqual((tg.PROMPT_MAX_WORDS, tg.PURPOSE_MAX_WORDS), (14, 16))
        self.assertEqual(tg.words("  Pick the base body,\n then the tool body. "), 8)
        self.assertEqual(tg.words(None), 0)

    def test_purpose_lines_are_one_short_line(self):
        long = {command: tg.words(line) for command, line in tg.PURPOSE.items()
                if tg.words(line) > tg.PURPOSE_MAX_WORDS or "\n" in line or not line.strip()}
        self.assertEqual(long, {}, f"purpose lines must be one line of at most {tg.PURPOSE_MAX_WORDS} words")

    def test_prompt_literals_are_one_short_line(self):
        long = [f"{where} ({tg.words(prompt)} words)" for where, _text, _has, prompt, has_prompt in scan_call_sites()
                if has_prompt and prompt is not None and (tg.words(prompt) > tg.PROMPT_MAX_WORDS or "\n" in prompt)]
        self.assertEqual(long, [], f"a prompt= is one line of at most {tg.PROMPT_MAX_WORDS} words")

    def test_scan_reads_the_call_sites(self):
        sites = scan_call_sites()
        self.assertGreater(len(sites), 100, "the scan found show_options(instructions=...) calls under Gui/")
        self.assertEqual(_literal(ast.parse('tr("a b" " c") % x', mode="eval").body), "a b c")
        self.assertEqual(_literal(ast.parse('"a" if x else "b c"', mode="eval").body), "b c")
        self.assertIsNone(_literal(ast.parse("note", mode="eval").body))

    def test_scan_follows_the_functions_that_hand_instructions_on(self):
        functions = panel_functions(_trees())
        self.assertEqual(functions["show_options"], (None, None))  # keyword-only
        self.assertEqual(functions["_panel"][0], 5)  # drawing_panels._panel(tool_id, title, fields, op, build, ...)
        self.assertNotIn("set_tool_context", functions)
        self.assertTrue(any(where.startswith("Gui/drawing_panels.py") for where, *_rest in scan_call_sites()))


class CompletenessTests(unittest.TestCase):
    """(c) and (d): complete on the merged tree only (see the module text and ``EXPECT_COMPLETE``)."""

    def _check(self, missing, what, note=""):
        if not missing:
            return
        text = f"{len(missing)} {what}:\n  " + "\n  ".join(missing) + note
        if not EXPECT_COMPLETE:
            self.skipTest("EXPECT_COMPLETE is False (lane branch); NOT passed -- " + text)
        self.fail(text)

    def test_c_long_instructions_have_a_prompt(self):
        unreadable = unreadable_sites()
        note = (f"\nnot checked, {len(unreadable)} call sites whose instructions are not a literal and give no "
                "prompt=:\n  " + "\n  ".join(unreadable)) if unreadable else ""
        self._check(missing_prompts(),
                    f"show_options calls with instructions over {tg.PROMPT_MAX_WORDS} words and no prompt=", note)

    def test_d_every_ribbon_command_has_a_purpose_line(self):
        commands = ribbon_commands()
        self.assertGreater(len(commands), 300)
        self._check(missing_purposes(),
                    f"of {len(commands)} ribbon commands (ribbon_spec.iter_buttons) without a "
                    "tool_guidance.PURPOSE line")


if __name__ == "__main__":
    unittest.main()
