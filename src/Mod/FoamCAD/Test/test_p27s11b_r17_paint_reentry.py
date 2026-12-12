# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane B run 17, BUG-4438: no event pump inside a paint (thin core, src/Gui).

R26 crashed in Qt6Gui (0xC0000005) after "QWidget::repaint: Recursive repaint detected". The dump: a console line
(``PythonConsole`` -> ``InteractiveInterpreter::runCode``, which turns on ``PythonTracing``) recomputed; the
recompute's ``SequencerBar::setValue`` pumped events; a main window paint ran Python (event filters, paint
handlers), and the console's trace callback, which calls ``processEvents`` every 200 ms of traced Python, painted
the window again inside that paint. The outer painter was left on a finished backing store.

Fix: ``GUIApplication::notify`` counts paint and update-request deliveries on the thread
(``GUIApplication::isPainting``); the trace callback and SequencerBar's pumps (``setValue``, ``checkAbort``,
``keepAlive``) do not pump, and the bar does not repaint itself, while it is set. Source contracts (they need a
FoamCADGui build to run); the live check is ``Test/p27s11b_r17_export_console_stress_check.py``. Plain CPython.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
_GUI = _MODULE.parents[1] / "Gui"  # src/Gui


def _read(name: str) -> str:
    return (_GUI / name).read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")


def _function(text: str, signature: str) -> str:
    start = text.index(signature)
    end = text.find("\n}\n", start)
    return re.sub(r"//[^\n]*", "", text[start:end])  # code only: a comment may name the call it guards


class PaintDepthBug4438(unittest.TestCase):
    def test_notify_counts_paint_and_update_request(self):
        text = _read("GuiApplication.cpp")
        scope = _function(text, "struct PaintScope")
        self.assertIn("QEvent::Paint", scope)
        self.assertIn("QEvent::UpdateRequest", scope)
        self.assertIn("++paintDepth", scope)
        self.assertIn("--paintDepth", text[text.index("~PaintScope()"):])
        notify = _function(text, "bool GUIApplication::notify(")
        # counted around the delivery itself, inside the try (an exception unwinds the scope)
        self.assertLess(notify.index("PaintScope paintScope(event->type())"), notify.index("QApplication::notify("))
        self.assertIn("thread_local int paintDepth", text)
        self.assertIn("static bool isPainting();", _read("GuiApplication.h"))

    def test_trace_callback_does_not_pump_inside_a_paint(self):
        body = _function(_read("PythonTracing.cpp"), "int PythonTracing::tracer_callback(")
        guard = body.index("!GUIApplication::isPainting()")
        self.assertLess(guard, body.index("QGuiApplication::processEvents()"))
        # the clock is not reset while skipped: the first traced event after the paint pumps
        self.assertLess(guard, body.index("lastCalledTime = currTime;\n        QGuiApplication::processEvents()"))

    def test_trace_callback_pumps_only_for_the_command_or_inside_a_timer(self):
        # BUG-4687/4695: leaving a sketch from the console deletes its task panel; a Python filter on the events that
        # sends pumped (with only child-removed and deferred-delete held, any other event of the teardown still did),
        # timers ran, and their widget walks met the half-deleted panel. The command's own Python pumps, and so does
        # Python a timer or a queued call runs: live checks wait inside menus and dialogs there.
        # Live: sketch_line_on_face_gui_check, and regions_list / pole_editor / sketch3d_style must not hang
        text = _read("PythonTracing.cpp")
        body = _function(text, "int PythonTracing::tracer_callback(")
        rule = ("(GUIApplication::deliveryDepth() <= Private::deliveryDepth\n"
                "            || GUIApplication::inTimerDelivery())")
        self.assertLess(body.index(rule), body.index("QGuiApplication::processEvents()"))
        self.assertIn("Private::deliveryDepth = GUIApplication::deliveryDepth();",
                      _function(text, "void PythonTracing::setPythonTraceEnabled("))
        scope = _read("GuiApplication.cpp")
        self.assertIn("innermostDelivery == QEvent::Timer || innermostDelivery == QEvent::MetaCall", scope)
        self.assertIn("innermostDelivery = type;", scope)
        self.assertIn("innermostDelivery = outer;", scope)
        self.assertNotIn("isTearingDown", scope)

    def test_sequencer_bar_does_not_pump_or_repaint_inside_a_paint(self):
        text = _read("ProgressBar.cpp")
        set_value = _function(text, "void SequencerBar::setValue(int step)")
        guard = set_value.index("GUIApplication::isPainting()")
        self.assertLess(guard, set_value.index("setValueEx"))  # QProgressBar::setValue repaints synchronously
        # BUG-4489: the bar pumps through GUIApplication::pumpEvents (a processEvents that is guarded in a restore)
        self.assertLess(guard, set_value.index("pumpEvents"))
        check = _function(text, "void SequencerBar::checkAbort()")
        self.assertLess(check.index("GUIApplication::isPainting()"), check.index("pumpEvents"))
        keep = _function(text, "void SequencerBar::keepAlive()")
        self.assertLess(keep.index("GUIApplication::isPainting()"), keep.index("pumpEvents"))


if __name__ == "__main__":
    unittest.main()
