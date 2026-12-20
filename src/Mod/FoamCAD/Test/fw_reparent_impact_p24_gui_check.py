# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W4-FW, BUG-3210: Move to assembly on a fixed part states the joint impact on its form, no modal box.

Baseline fault (P24-W3E-003): Move to assembly on a part with a grounded joint opened a modal QMessageBox "Repair
joint impact" after Enter on the form, which blocked the D9 Enter / Esc handling and the input tools; Enter on that
box picked its default, Cancel, so nothing moved.
Acceptance: the form says which grounded joint moves with the part before anything is committed, Enter on the form
moves the part into the other assembly in one undo step with no modal dialog, and Esc closes the form.
Run: python <gui_slot.py> p24-fw --runtime b --script Test/fw_reparent_impact_p24_gui_check.py --json <out.json>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def options_texts(_doc):
    """The visible texts of the options form (its instructions line among them)."""
    import FoamGui
    from PySide6 import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    return [w.text() for w in dock.findChildren(QtWidgets.QLabel) if w.isVisible() and w.text()] if dock else []


def assemblies_of(doc, name):
    return [o.Name for o in doc.getObject(name).InList if o.TypeId == "Assembly::AssemblyObject"]


def scenario(live, lane):
    live.esc_to_idle()
    mm = live.mm
    bad = []
    for op, params in (("CAD.PRIMITIVE.CREATE", dict(kind="box", name="PartE", length=mm(10), width=mm(10),
                                                     height=mm(6))),
                       ("CAD.ASSEMBLY.CREATE", dict(name="Asm")),
                       ("CAD.ASSEMBLY.INSERT", dict(assembly="Asm", source="PartE", name="LE")),
                       ("CAD.ASSEMBLY.GROUND", dict(assembly="Asm", target="LE", mode="fix")),
                       ("CAD.ASSEMBLY.CREATE", dict(name="Sub", parent="Asm"))):
        good, reply = live.ex(op, **params)
        if not good:
            bad.append("%s: %s" % (op, str(reply)[:200]))
    if not lane.check(not bad, "fixture: LE fixed in Asm (a grounded joint), sub-assembly Sub", bad):
        return
    for attempt in ("esc", "enter"):
        live.esc_to_idle()
        live.select("LE")
        live.open_tool("FoamCAD_AssemblyReparent")
        end = time.monotonic() + 6.0
        while time.monotonic() < end and live.active().get("options_tool") is None:
            time.sleep(0.3)
        texts = live.gui(options_texts)
        live.shot("reparent-form-%s" % attempt)
        lane.check(any("move with it" in t and "Joint" in t for t in texts),
                   "%s: the form states the grounded joint that moves with LE before the commit" % attempt, texts)
        undo0 = live.undo() or 0
        if attempt == "esc":
            live.keys("Escape", wait_ms=1000)
            time.sleep(1.0)
            lane.check(live.active().get("options_tool") is None and (live.undo() or 0) == undo0,
                       "Esc closes the form in one press with no undo step")
            continue
        live.keys("Return", wait_ms=1500)
        if live.active().get("options_tool") is not None and (live.undo() or 0) == undo0:
            # D5 / BUG-4221: in a form nothing was changed in, the first Enter asks; the second applies the values shown
            live.keys("Return", wait_ms=1500)
        end, after = time.monotonic() + 20.0, undo0
        while time.monotonic() < end and after < undo0 + 1:
            time.sleep(0.5)
            after = live.undo() or 0
        modal = [d.get("title") for d in live.ui().get("dialogs") or [] if d.get("modal")]
        parent = live.gui(lambda doc: assemblies_of(doc, "LE"))
        lane.check(after == undo0 + 1 and not modal and "Sub" in parent,
                   "Enter on the form moves the fixed LE into Sub in one undo step, with no modal dialog",
                   "undo %s -> %s, modal %s, LE in %s" % (undo0, after, modal, parent))
        live.shot("reparent-after-enter")
        if modal:
            live.keys("Escape", wait_ms=800)
    live.esc_to_idle()


L.run(scenario, "fw_reparent_impact", timeout=400)
