# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-2446, a tool does not remember a value that describes one model.

Since PLAN-027 lane B (`options_host.RECALL_LAST_USED` is off, BUG-3678 and others) every tool opens at its
declared defaults, so the preset and the template are not carried either. Driven through the real commands and
Options cards on two bodies:

* Refinement Volume (the tool whose remembered flow failed in cfd_solver_prep_gui_check): applied on body A
  with the wake preset and flow +y, nothing is stored; opened on body B the flow and the preset show their
  default (None); with the preset set to wake the exact cfd_solver_prep case "wake with no flow direction is refused naming the
  flow" holds, with nothing committed.
* The same on B after a stored memory from an old profile holding flow "+x" and the preset: neither is used.
* Create Enclosure: applied on A with flow +y and a non-default Template; opened on B the flow axis shows
  +x and the Template External, their defaults.

Prints ``[PASS]``/``[FAIL]`` lines and a final summary; exits 1 on any failure.

    python Distribution/gui_evidence.py --skip-build-check --script Test/remember_model_fields_gui_check.py
"""
import sys
import time
import traceback
from pathlib import Path

REFINE = "Refinement Volume"
ENCLOSURE = "Enclosure"


def main():
    import FoamApp
    import FoamGui
    import Part
    from FoamApp import Vector as V
    from PySide6 import QtCore, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # job_wait
    from job_wait import resolve, wait_idle
    from Gui import options_host, toolmode
    from Gui.commands import ENCLOSURE_TEMPLATE_LABELS, session
    from Gui.history_observer import install as install_history

    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    Q = QtCore.Qt
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def settle(ms=60):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def dock():
        found = options_host._find()
        return found if found is not None and found.isVisible() else None

    def select(doc, name):
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, name, "")
        settle(150)

    def open_tool(command):
        FoamGui.runCommand(command, 0)
        settle(1200)
        form = dock()
        if form is not None and getattr(form, "_foamcad_preview_timer", None) is not None:
            form._foamcad_preview_timer.stop()
        return form

    def text_of(form, name):
        return form._foamcad_fields[name][0].currentText()

    def choose(form, name, value):
        box = form._foamcad_fields[name][0]
        index = box.findText(value)
        if index < 0:
            raise ValueError("%s has no choice %r" % (name, value))
        box.setCurrentIndex(index)  # a user change: the form marks the field edited
        settle(150)
        if getattr(form, "_foamcad_preview_timer", None) is not None:
            form._foamcad_preview_timer.stop()

    def number_field(form):
        """A spin box to press Enter in (a combo box keeps Enter for its popup)."""
        for widget, _units in form._foamcad_fields.values():
            if isinstance(widget, QtWidgets.QAbstractSpinBox) and widget.isVisibleTo(form):
                return widget
        return None

    def enter_commits(doc, form, label):
        undo0 = doc.UndoCount
        field = number_field(form)
        if field is None:
            check("%s: the card has a number field for Enter" % label, False)
            return False
        field.setFocus(Q.OtherFocusReason)
        settle(100)
        QtTest.QTest.keyClick(field, Q.Key_Return)
        end = time.time() + 60
        while time.time() < end and doc.UndoCount == undo0:
            settle(50)
        wait_idle()
        settle(500)
        ok = doc.UndoCount == undo0 + 1
        check("%s: Enter commits one undo step (undo +%d)" % (label, doc.UndoCount - undo0), ok)
        return ok

    def close_form():
        form = options_host._find()
        if form is not None and hasattr(form, "_foamcad_close"):
            form._foamcad_close()
        try:
            toolmode.disarm("remember check")
        except Exception:  # noqa: BLE001
            pass
        settle(300)

    def refused_naming_flow(doc, form, label):
        undo0 = doc.UndoCount
        result = resolve(form._foamcad_apply())  # the routed result once it ended (never a pending Receipt)
        if result is None:
            # The commit gate refused before running: the failed preview already holds the facade's refusal,
            # and the panel's status line is where the user reads it.
            message = form._foamcad_status.text()
            refused = True
        else:
            message = getattr(result, "message", "") or ""
            refused = not result.succeeded
        check("%s: wake with no flow direction is refused naming the flow: %s%s"
              % (label, "(status line) " if result is None else "", message[:160]),
              refused and "flow" in message.lower())
        check("%s: nothing committed (undo +%d)" % (label, doc.UndoCount - undo0), doc.UndoCount == undo0)

    doc = FoamApp.newDocument("RememberModelFields")
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        for name, place in (("BodyA", V(0, 0, 0)), ("BodyB", V(0, 200, 0))):
            obj = doc.addObject("Part::Feature", name)
            obj.Shape = Part.makeBox(100, 20, 20, place)
        doc.recompute()
        session(doc)
        install_history().reconcile(doc, "remember check fixture")
        FoamGui.activeDocument().activeView().fitAll()
        settle(500)

        # ------------------------------------------------ Refinement Volume
        options_host.save_options(REFINE, {})
        select(doc, "BodyA")
        form = open_tool("FoamCAD_RefinementVolume")
        check("Refinement Volume opens its card on body A", form is not None)
        if form is not None:
            choose(form, "preset", "wake")
            choose(form, "flow_axis", "+y")
            enter_commits(doc, form, "refinement on A (wake, flow +y)")
            carry = options_host.load_options(REFINE).get("carry", {})
            check("refinement stores neither the flow nor the preset (%s)" % sorted(carry), not carry)
        close_form()

        select(doc, "BodyB")
        form = open_tool("FoamCAD_RefinementVolume")
        check("Refinement Volume opens its card on body B", form is not None)
        if form is not None:
            check("refinement on B: flow shows its default None (%r)" % text_of(form, "flow_axis"),
                  text_of(form, "flow_axis") == "None")
            check("refinement on B: the preset shows its default None (%r)" % text_of(form, "preset"),
                  text_of(form, "preset") == "None")
            choose(form, "preset", "wake")  # cfd_solver_prep's case: the wake preset, no flow chosen
            refused_naming_flow(doc, form, "refinement on B after a remembered flow")
        close_form()

        # An old profile stored the flow before BUG-2446: the stored "+x" is dropped on reading.
        options_host.save_options(REFINE, {"carry": {"flow_axis": ["choice", "+x"], "preset": ["choice", "wake"]},
                                           "before": {}})
        select(doc, "BodyB")
        form = open_tool("FoamCAD_RefinementVolume")
        check("Refinement Volume opens on B with an old stored memory", form is not None)
        if form is not None:
            check("old memory: the stored flow +x is dropped (%r)" % text_of(form, "flow_axis"),
                  text_of(form, "flow_axis") == "None")
            check("old memory: the stored preset is not used (%r)" % text_of(form, "preset"),
                  text_of(form, "preset") == "None")
            choose(form, "preset", "wake")
            refused_naming_flow(doc, form, "old memory")
        close_form()

        # ------------------------------------------------ Create Enclosure
        template = next(label for label in ENCLOSURE_TEMPLATE_LABELS if label != "External")
        options_host.save_options(ENCLOSURE, {})
        select(doc, "BodyA")
        form = open_tool("FoamCAD_EnclosureBox")
        check("Create Enclosure opens its card on body A", form is not None)
        if form is not None:
            choose(form, "flow_axis", "+y")
            choose(form, "template", template)
            enter_commits(doc, form, "enclosure on A (flow +y, template %s)" % template)
        close_form()
        select(doc, "BodyB")
        form = open_tool("FoamCAD_EnclosureBox")
        check("Create Enclosure opens its card on body B", form is not None)
        if form is not None:
            check("enclosure on B: flow axis shows its default +x (%r)" % text_of(form, "flow_axis"),
                  text_of(form, "flow_axis") == "+x")
            check("enclosure on B: the template shows its default External, not %r (%r)"
                  % (template, text_of(form, "template")), text_of(form, "template") == "External")
        close_form()
    except Exception:  # noqa: BLE001 - a raise is a failed check, not a stopped run
        traceback.print_exc()
        check("remember check completes without exception", False)
    finally:
        close_form()
        FoamGui.Selection.clearSelection()
        for tool in (REFINE, ENCLOSURE):
            options_host.save_options(tool, {})
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
        settle(200)
    print("REMEMBER MODEL FIELDS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "remember_model_fields_gui_check"):
    sys.exit(main())
