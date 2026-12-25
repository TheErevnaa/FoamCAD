# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A3-01 / A3-04: the Sketcher core patch, read as source.

A3-01: a dimension's value is typed in a box at the cursor in the 3D view, not
in a modal dialog, both when the dimension is placed and on a double-click.
A3-04: an idle Esc in a sketch clears the selection instead of leaving.

The live behaviour is `sketch_dimension_inplace_gui_check.py`; this pins the
contract the C++ must keep (transactions, every commit path, the fallback),
because a refactor that drops one of them compiles and still mostly works.

Runs without FoamCAD.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parents[3]
_GUI = _SRC / "Mod" / "Sketcher" / "Gui"


def _read(name: str) -> str:
    return (_GUI / name).read_text(encoding="utf-8")


def _body(text: str, signature: str) -> str:
    """The brace-balanced body that follows `signature`."""
    start = text.index("{", text.index(signature))
    depth = 0
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start:i + 1]
    raise AssertionError("unbalanced body: " + signature)


class TestTheInPlaceBox(unittest.TestCase):
    def setUp(self):
        self.header = _read("EditDatumDialog.h")
        self.source = _read("EditDatumDialog.cpp")

    def test_the_entry_point_is_declared_with_its_reason(self):
        self.assertRegex(self.header, r"static bool editInPlace\(Sketcher::SketchObject\* pcSketch, int ConstrNbr, "
                                      r"bool placed\);")  # BUG-4267/4375: no transaction to reopen
        self.assertIn("FoamCAD PLAN-021 A3-01", self.header)
        self.assertIn("core change", self.header)

    def test_it_falls_back_without_a_view_or_with_conflicts(self):
        body = _body(self.source, "bool EditDatumDialog::editInPlace(")
        self.assertIn("isDimensional()", body)
        self.assertIn("hasConflicts()", body)
        self.assertIn("qobject_cast<Gui::View3DInventor*>", body)
        self.assertEqual(body.count("return false;"), 2)

    def test_the_box_is_a_bound_quantity_box_named_for_the_checks(self):
        body = _body(self.source, "void EditDatumDialog::startInPlace(")
        self.assertIn("new Gui::QuantitySpinBox(host)", body)
        self.assertIn('setObjectName(QStringLiteral("SketcherInPlaceDatum"))', body)
        self.assertIn("bind(sketch->Constraints.createPath(ConstrNbr))", body)  # expressions work
        self.assertIn("Base::toDegrees", body)  # angles are typed in degrees
        self.assertIn("QCursor::pos()", body)
        self.assertIn("std::clamp", body)  # never off the view
        self.assertIn("qApp->installEventFilter(this)", body)  # click-away commits
        self.assertIn("selectNumber()", body)

    def test_every_way_out_commits_or_cancels(self):
        body = _body(self.source, "bool EditDatumDialog::eventFilter(")
        for key in ("Qt::Key_Return", "Qt::Key_Enter", "Qt::Key_Tab"):
            self.assertIn(key, body)
        self.assertRegex(body, r"Qt::Key_Escape\) \{\s+finishInPlace\(false\);")
        self.assertIn("QEvent::FocusOut", body)
        # BUG-3105 (W1-A r2/r3): only the person moving the focus commits (Tab, a click, a shortcut); the box's own
        # menu (PopupFocusReason), a window switch (ActiveWindowFocusReason) and the view taking the focus on a
        # re-activation (OtherFocusReason) are not a way out
        commit = body[body.index("QEvent::FocusOut"):body.index("finishInPlace(true)", body.index("QEvent::FocusOut"))]
        for reason in ("Qt::TabFocusReason", "Qt::BacktabFocusReason", "Qt::MouseFocusReason",
                       "Qt::ShortcutFocusReason"):
            self.assertIn(reason, commit)
        for reason in ("Qt::PopupFocusReason", "Qt::ActiveWindowFocusReason", "Qt::OtherFocusReason"):
            self.assertNotIn(reason, commit)
        # back in the window: the box takes the keyboard again and, with nothing typed, selects the number again
        self.assertRegex(body, r"QEvent::ApplicationActivate[\s\S]+reclaimInPlaceFocus\(this, inPlace, inPlaceStart\)")
        helper = _body(self.source, "static void reclaimInPlaceFocus(")
        self.assertRegex(helper, r"setFocus\(Qt::ActiveWindowFocusReason\)[\s\S]+selectNumber\(\)")
        self.assertIn("QEvent::MouseButtonPress", body)
        self.assertIn("formulaOpen", body)  # the expression editor is not a click-away
        self.assertIn("activePopupWidget()", body)

    def test_the_box_keeps_the_keyboard_after_the_double_click_that_opened_it(self):
        # BUG-3578: the view took the focus back at the end of the opening double-click; typed digits became view
        # shortcuts. The box reclaims the focus on the next turn after opening and whenever code (not the person)
        # moves it away; the person's Tab, click or shortcut still commits.
        start = _body(self.source, "void EditDatumDialog::startInPlace(")
        self.assertLess(start.index("inPlace->setFocus("), start.index("reclaimInPlaceFocus(this, inPlace, inPlaceStart)"))
        body = _body(self.source, "bool EditDatumDialog::eventFilter(")
        focus_out = body[body.index("QEvent::FocusOut"):body.index("QEvent::ApplicationActivate")]
        self.assertRegex(focus_out, r"finishInPlace\(true\);\s+\}\s+else if \(reason != Qt::ActiveWindowFocusReason "
                                    r"&& reason != Qt::PopupFocusReason\) \{\s+reclaimInPlaceFocus\(")
        helper = _body(self.source, "static void reclaimInPlaceFocus(")
        self.assertIn("QTimer::singleShot(0, context", helper)
        self.assertIn("box->isVisible() && !box->hasFocus()", helper)

    def test_esc_keeps_a_placed_dimension_and_restores_an_edited_one(self):
        body = _body(self.source, "void EditDatumDialog::finishInPlace(")
        self.assertRegex(body, r"if \(inPlacePlaced\) \{\s+Gui::Command::commitCommand\(\);")
        self.assertIn("Gui::Command::abortCommand();", body)
        self.assertIn("applyInPlace();", body)
        self.assertNotIn("openCommand", body)  # BUG-4267/4375: the armed tool's next pick opens its own
        self.assertLess(body.index("inPlaceDone = true;"), body.index("applyInPlace();"))

    def test_a_value_is_one_undo_step_with_the_placement(self):
        body = _body(self.source, "void EditDatumDialog::applyInPlace(")
        self.assertIn('"setDatum(%i,App.Units.Quantity(\'%.17g %s\'))"', body)  # P29-097: full precision
        self.assertIn("performAutoScale", body)
        self.assertEqual(body.count("Gui::Command::commitCommand();"), 1)
        self.assertIn("refuseDimension(", body)  # F-4-2: an existing dimension too
        self.assertNotIn("openCommand", body)  # the caller's transaction, not a second one


class TestTheCallers(unittest.TestCase):
    def test_placing_with_a_constraint_tool_uses_the_box(self):
        source = _read("CommandConstraints.cpp")
        # BUG-3603: the box owns the open command, so no auto recompute and no commit before the value is typed
        self.assertRegex(source, r"inPlace = EditDatumDialog::editInPlace\(sketch, ConStr\.size\(\) - 1, true\);")
        self.assertRegex(source, r"if \(!inPlace\) \{\s+tryAutoRecompute\(sketch\);")

    def test_the_dimension_tool_hands_its_transaction_to_the_box(self):
        source = _read("CommandConstraints.cpp")
        self.assertIn("bool keepTransactionOnExit = false;", source)
        self.assertRegex(source, r"if \(!keepTransactionOnExit\) \{[^}]*abortCommand\(\);")
        self.assertIn("void resetTool(bool keepTransaction = false)", source)
        body = _body(source, "void finalizeCommand()")
        self.assertIn("toEdit.size() == 1", body)
        self.assertIn("EditDatumDialog::editInPlace(Obj, toEdit.front(), true)", body)
        self.assertRegex(body, r"if \(continuous\) \{\s+resetTool\(true\);")
        self.assertRegex(body, r"keepTransactionOnExit = true;\s+sketchgui->purgeHandler\(\);")

    def test_double_click_edits_in_place_inside_its_transaction(self):
        source = _read("ViewProviderSketch.cpp")
        body = _body(source, "void ViewProviderSketch::editDoubleClicked(")
        opened = re.search(r'openCommand\(\s*QT_TRANSLATE_NOOP\("Command", "Modify sketch constraints"\)\)',
                           body).start()
        inplace = body.index("EditDatumDialog::editInPlace(getSketchObject(), id, false)")
        self.assertLess(opened, inplace)


class TestEscapeStaysInTheSketch(unittest.TestCase):
    def test_an_idle_escape_clears_the_selection(self):
        source = _read("ViewProviderSketch.cpp")
        self.assertRegex(source, r"if \(!pressed && viewProviderParameters\.handleEscapeButton\) \{\s+"
                                 r"Gui::Selection\(\)\.clearSelection\(\);")
        self.assertIn("FoamCAD PLAN-021 A3-04", source)

    def test_the_seed_switches_leaving_off(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from foamcad.support.defaults import SKETCHER_GROUP, settings
        self.assertEqual([(s.group, s.name, s.value) for s in settings("A3-04")],
                         [(SKETCHER_GROUP, "LeaveSketchWithEscape", False)])
        self.assertTrue(re.search(r"handleEscapeButton =\s+!hSketch->GetBool\(\"LeaveSketchWithEscape\", true\)",
                                  _read("ViewProviderSketch.cpp")))


class TestOneUndoStepPerTrimDrag(unittest.TestCase):
    """PLAN-021 A3-12: every edge trimmed along one press-drag-release is one transaction."""

    def setUp(self):
        self.text = _read("DrawSketchHandlerTrimming.h")

    def test_press_opens_release_closes(self):
        press = _body(self.text, "bool pressButton(Base::Vector2d onSketchPos) override")
        self.assertIn('openCommand(QT_TRANSLATE_NOOP("Command", "Trim edges"))', press)
        self.assertIn("dragTrims = 0;", press)
        release = _body(self.text, "bool releaseButton(Base::Vector2d onSketchPos) override")
        self.assertLess(release.index("executeCommands(onSketchPos)"), release.index("commitCommand()"))
        self.assertIn("abortCommand()", release)  # a click that trimmed nothing leaves no empty step

    def test_inside_a_drag_no_step_of_its_own(self):
        execute = _body(self.text, "void executeCommands(Base::Vector2d onSketchPos)")
        self.assertIn("if (!mousePressed) {\n                    Gui::Command::openCommand", execute)
        self.assertIn("++dragTrims;", execute)


if __name__ == "__main__":
    unittest.main()
