# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-FQ (live), BUG-3223: a re-edit panel never opens with another feature's typed values.

Every re-edit opens under the one tool id "FeatureEdit"; the options memory (2C.5) recalls the last apply's typed
value wherever the new form's default equals the one that value replaced. So re-editing box B (10 mm) right after
box A was re-edited from 10 to 15 mm opened B at 15 mm, and Enter would have committed A's value to B. Same defect
as Thicken's re-edit (BUG-3182 r2). Two 10 mm boxes; A re-edited to 15 from its double-click panel (Enter: one
undo step); then B's panel must show its own 10 mm, and Esc closes it with no undo step and B unchanged.
Driven only by the MCP input tools (the Structure dock double-click, the field, Enter, Esc).
Run: python <gui_slot.py> <token> --runtime b --script Test/bug3223_feature_edit_recall_gui_check.py --json <out>
"""
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def boxes(live):
    mm = live.mm
    for name, x in (("BoxA", 0.0), ("BoxB", 30.0)):
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(10), width=mm(10), height=mm(10),
                position=[mm(x), mm(0), mm(0)])
    return live.gui(names)


def names(_doc):
    import FoamApp
    return [(o.Name, o.Label, o.TypeId) for o in FoamApp.ActiveDocument.Objects]


def lengths(_doc):
    import FoamApp
    doc = FoamApp.ActiveDocument
    found = {o.Label: o for o in doc.Objects}
    return {name: round(float(found[name].Length.Value), 6) for name in ("BoxA", "BoxB") if name in found}


def report(_doc):
    import FoamApp
    doc = FoamApp.ActiveDocument
    import FoamGui
    from PySide import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    status = getattr(dock, "_foamcad_status", None) if dock is not None else None
    labels = [w.text() for w in dock.findChildren(QtWidgets.QLabel) if w.isVisible() and w.text()][:12]         if dock is not None else []
    return {"status": status.text() if status is not None else None, "labels": labels, "undo_mode": doc.UndoMode, "undo": list(doc.UndoNames)[:3], "objects": [(o.Name, o.Label) for o in doc.Objects]}


def number(field):
    found = re.search(r"-?\d+(?:[.,]\d+)?", str((field or {}).get("value", "")))
    return float(found.group(0).replace(",", ".")) if found else None


def open_edit(live, label):
    live.esc_to_idle()
    live.ptr(action="double_click", widget="FoamCADStructure", item=label, wait_ms=1500)
    end = time.monotonic() + 8.0
    while live.active().get("options_tool") != "FeatureEdit" and time.monotonic() < end:
        time.sleep(0.3)
    return live.active().get("options_tool") == "FeatureEdit"


def scenario(live, lane):
    lane.note("fixture: %s" % boxes(live))
    lane.check(live.gui(lengths) == {"BoxA": 10.0, "BoxB": 10.0}, "fixture: two 10 mm boxes", live.gui(lengths))

    opened = open_edit(live, "BoxA")
    lane.check(opened, "a double-click on BoxA opens its re-edit panel", live.active())
    if opened:
        lane.check(number(live.field("length")) == 10.0, "BoxA's panel shows its own Length 10",
                   live.field("length"))
        undo0 = live.undo()
        typed = live.set_field("length", "15", then="Return")
        lane.note("typed 15 + Enter -> %s; panel status %s" % (str(typed)[:200], (live.panel() or {}).get("status")))
        end = time.monotonic() + 20.0
        while (live.undo() or 0) < (undo0 or 0) + 1 and time.monotonic() < end:
            time.sleep(0.3)
        if live.gui(lengths)["BoxA"] != 15.0:
            panel = live.panel() or {}
            lane.note("after Enter: active %s, panel texts %s, report %s" % (
                live.active(), [f.get("text") or f.get("value") for f in panel.get("fields") or []][:40],
                live.gui(report)))
        entered = live.undo() == undo0 + 1 and live.gui(lengths)["BoxA"] == 15.0
        lane.check(entered, "Enter commits BoxA at 15 mm in one undo step", (undo0, live.undo(), live.gui(lengths)))
        if not entered and live.active().get("options_tool") == "FeatureEdit":
            done = live.commit("Done")
            time.sleep(2.0)
            lane.note("diag: Done after Enter -> %s; undo %s, lengths %s, report %s" % (
                str(done)[:200], live.undo(), live.gui(lengths), live.gui(report)))
    live.esc_to_idle()

    opened = open_edit(live, "BoxB")
    lane.check(opened, "a double-click on BoxB opens its re-edit panel", live.active())
    if opened:
        shown = live.field("length")
        lane.check(number(shown) == 10.0, "BUG-3223: BoxB's panel shows its own Length 10, not BoxA's typed 15",
                   shown)
        undo1 = live.undo()
        presses = live.esc_to_idle()
        lane.check(presses == 1 and live.undo() == undo1 and live.gui(lengths)["BoxB"] == 10.0,
                   "Esc closes BoxB's panel in one press, no undo step, BoxB still 10 mm",
                   (presses, undo1, live.undo(), live.gui(lengths)))


L.run(scenario, "bug3223_feature_edit_recall_gui_check", timeout=600)
