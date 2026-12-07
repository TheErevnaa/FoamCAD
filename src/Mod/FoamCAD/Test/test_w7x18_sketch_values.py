# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X18: the pure parts of the sketch value-box rows (plain CPython).

BUG-3482  a value typed in the Options dock is committed from the event loop, never inside the focus change a
          move over the view causes (the tool's mouse handler focuses its on-view box; a commit there that
          completes the step ran the handler on freed memory: access violation).
BUG-3483  Tab to the next value box only sets the value; Enter or a click locks every value set so far.
BUG-3486  a refused value's reason shows in full under the boxes (status line + box tooltip), not elided.

The live halves are ``w7x18_sketch_p24_gui_check.py``. Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                     PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_GUI = types.ModuleType("FoamGui")
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})

with _STUBS:
    from Gui import options_host, sketch_values  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _source():
    return (_MODULE / "Gui" / "sketch_values.py").read_text(encoding="utf-8")


def _body(source, start, end):
    return source[source.index(start):source.index(end)]


class CommitFromTheEventLoop(unittest.TestCase):
    """BUG-3482."""

    def test_editing_finished_defers_the_commit(self):
        rebuild = _body(_source(), "    def rebuild(", "    def nudge(")
        self.assertIn("editingFinished.connect(lambda b=box, s=spin: self.commit_later(b, s))", rebuild)
        self.assertNotIn("editingFinished.connect(lambda b=box, s=spin: self.commit(b, s))", rebuild)

    def test_commit_later_posts_to_the_event_loop(self):
        body = _body(_source(), "    def commit_later(", "    def commit(")
        self.assertIn("QTimer.singleShot(0", body)
        self.assertIn("self.commit(box, spin)", body)

    def test_the_commit_checks_the_widgets_are_still_alive(self):
        body = _body(_source(), "    def commit(", "    def _lock(")
        self.assertIn("_alive(box) and _alive(spin)", body)


class TabSetsEnterLocks(unittest.TestCase):
    """BUG-3483."""

    def test_tab_only_records_the_value(self):
        body = _body(_source(), "    def commit(", "    def _lock(")
        tab = body[body.index("        if tabbed:\n"):body.index("        else:\n            self._lock([spin])")]
        self.assertIn("self.tabbed.append(spin)", tab)
        self.assertNotIn("Key_Return", tab)
        self.assertNotIn("_lock(", tab)

    def test_enter_locks_tabbed_values_first_and_skips_hidden_boxes(self):
        body = _body(_source(), "    def _lock(", "    def _refused(")
        self.assertIn("self.tabbed + [", body)
        self.assertIn("self.tabbed = []", body.replace("queue, self.tabbed =", "self.tabbed = []  #"))
        self.assertIn("spin.isVisible()", body)
        self.assertIn("Key_Return", body)

    def test_enter_in_an_untouched_box_accepts_the_tabbed_values(self):
        source = _source()
        self.assertIn('returnPressed.connect(lambda b=box: setattr(self, "entered", b))', source)
        body = _body(source, "    def commit(", "    def _lock(")
        self.assertIn("if entered and not tabbed:", body)

    def test_a_new_step_starts_clean(self):
        rebuild = _body(_source(), "    def rebuild(", "    def nudge(")
        self.assertIn('self.tabbed, self.refusal_text = [], ""', rebuild)


class RefusalReadable(unittest.TestCase):
    """BUG-3486."""

    def test_reason_text(self):
        self.assertEqual(sketch_values.refusal("abc", False), "'abc' is not a number with a unit the box takes")

    def test_status_line_under_the_boxes(self):
        rebuild = _body(_source(), "    def rebuild(", "    def nudge(")
        self.assertIn('setObjectName(VALUES_NAME + "Status")', rebuild)
        self.assertIn("setWordWrap(True)", rebuild)
        # input_tools lists labels whose objectName ends with "Status" as the panel's messages
        self.assertTrue((sketch_values.VALUES_NAME + "Status").endswith("Status"))

    def test_refusal_and_acceptance_update_it(self):
        source = _source()
        commit = _body(source, "    def commit(", "    def _lock(")
        self.assertIn("self._refused(box, why)", commit)
        self.assertIn('self._refused(box, "")', commit)
        refused = _body(source, "    def _refused(", "    def _escape(")
        self.assertIn("box.setToolTip(why)", refused)
        self.assertIn("self.refusal_label.setVisible(bool(why))", refused)


class ClickAcceptsATypedDefault(unittest.TestCase):
    """BUG-3484: a typed value equal to the opening value (Sized Rectangle's width 20) is still the user's value;
    a click on empty canvas accepts it, as Enter does."""

    def test_typed_value(self):
        field = options_host.OptionField
        form = (field("width", "Width"), field("height", "Height"),
                field("plane", "Plane", kind="choice", choices=("XY", "XZ")))
        self.assertTrue(options_host.typed_value(form, {"width"}))
        self.assertFalse(options_host.typed_value(form, {"plane"}))
        self.assertFalse(options_host.typed_value(form, set()))
        # the old test alone: typed 20 over the default 20 is no change
        self.assertFalse(options_host.has_pending_value(form, set()))

    def test_the_empty_click_counts_it(self):
        source = _gui("options_host.py")
        body = _body(source, "    def leave(reason):", "        if action == \"commit\":")
        self.assertIn('reason == "empty_click" and gate[0] and typed_value(fields, edited)', body)
        # a selection tool (Offset Entities) whose click cleared its target takes it back for a typed default too
        click = _body(source, "    def empty_canvas_click(", "    def sketch_handle_press(")
        self.assertIn("pending_value(any_setting=True) or typed_value(fields, edited)", click)


def _gui(name):
    return (_MODULE / "Gui" / name).read_text(encoding="utf-8")


def _pure(name, *defs):
    """The named top-level definitions of a Gui module, run alone (the module needs FoamCAD to import)."""
    import ast

    tree = ast.parse(_gui(name))
    keep = [n for n in tree.body if getattr(n, "name", None) in defs
            or (isinstance(n, ast.Assign) and any(getattr(t, "id", None) in defs for t in n.targets))]
    space = {}
    exec(compile(ast.Module(body=keep, type_ignores=[]), name, "exec"), space)  # noqa: S102 - our own source
    return space


class ExtrudeRegionTurnsOblique(unittest.TestCase):
    """BUG-3485."""

    def test_facing_is_the_end_on_test(self):
        facing = _pure("commands_sketch.py", "FACING", "facing")["facing"]
        self.assertTrue(facing((0, 0, 1), (0, 0, -1)))  # top view of an XY sketch
        self.assertTrue(facing((0, 0, 2), (0.1, 0, 1)))
        self.assertFalse(facing((0, 0, 1), (-0.577, 0.577, -0.577)))  # isometric
        self.assertFalse(facing((0, 0, 1), (1, 0, 0)))
        self.assertFalse(facing((0, 0, 0), (0, 0, 1)))

    def test_the_view_turns_before_pull_starts(self):
        source = _gui("commands_sketch.py")
        body = _body(source, "        def pull():", "        if gui.getInEdit() is None:")
        self.assertLess(body.index("_oblique_if_facing("), body.index('runCommand("FoamCAD_Pull")'))
        helper = _body(source, "def _oblique_if_facing(", "class SketchExtrudeRegion(")
        self.assertIn("viewIsometric()", helper)


class CustomizeTakesEscAndClose(unittest.TestCase):
    """BUG-3487."""

    def test_customize_is_opened_modal_with_a_named_close(self):
        body = _body(_gui("shortcuts.py"), "def open_stock_customize(", "def show_dialog(")
        self.assertIn('runCommand("Std_DlgCustomize")', body)
        self.assertIn("setWindowModality(QtCore.Qt.ApplicationModal)", body)
        self.assertIn("setObjectName(CUSTOMIZE_CLOSE)", body)
        self.assertIn("setFocus()", body)

    def test_both_ways_in_use_it(self):
        sheet = _body(_gui("shortcuts.py"), "    def open_customize():", "    def open_assign():")
        self.assertIn("open_stock_customize()", sheet)
        self.assertNotIn("runCommand", sheet)
        self.assertIn('if action == "Std_DlgCustomize":', _gui("ribbon.py"))
        self.assertIn("open_stock_customize()", _gui("ribbon.py"))


if __name__ == "__main__":
    unittest.main()
