# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-L, BUG-3065 / BUG-3066 live: Fix Feature tells each facade warning once, and a chamfer in its error
state (empty shape) leaves no "Reading failed from embedded file: Chamfer.Shape.bin (0 bytes ...)" in the Report view.

BUG-3065 (1-G2 live run): `commands.invoke` echoes every warning of the result, and Fix Feature's own report echoed
each one again. Python fix (Gui/commands_history.py), so this half passes on runtime c.
BUG-3066 (1-G2 live run): a feature in its error state has an empty shape, stored as a 0-byte .bin entry; the binary
BREP reader (Part TopoShape::importBinary) rejected it when the GUI applied a change set or copied the object. Fixed
by the core patch W1/L/PATCH-core-toposhape-importbinary-bug3066.diff, so this half fails until the lead builds it.

Fixtures over MCP (facade), as the 1-G2 check: a 20 mm box minus a through cylinder r3, a 1 mm chamfer on the hole's
top rim; "upstream": the cylinder shortened and restored (the chamfer stays an error state until a retry); "size":
the chamfer's size set to 50 mm. Fix Feature is opened from the ribbon and answered with the MCP input tools.
Run: python <gui_slot.py> <token> --runtime c --script Test/bug3065_fix_feature_echo_p24_gui_check.py --json <out>
"""
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

import FoamApp as App  # noqa: E402

SAID = []  # what the GUI told the user (statusbar user_message / user_warning), read only


def wait_for(test, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.5)
    return False


def listen():
    """Record what the GUI tells the user (wraps statusbar.notify, behind user_message/warning/error; read only)."""
    for mod in ("Gui.statusbar", "statusbar"):
        m = sys.modules.get(mod)
        if m is None or getattr(m, "_l_wrapped", False):
            continue
        real = m.notify
        m.notify = lambda text, level="message", *rest, real=real: (SAID.append((level, str(text).strip())),
                                                                     real(text, level, *rest))[1]
        m._l_wrapped = True
    return True


def report_text():
    """The Report view's text (read only)."""
    import FoamGui
    from PySide6 import QtWidgets
    texts = []
    for dock in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget):
        if dock.objectName() in ("Report view", "ReportView") or "Report" in dock.windowTitle():
            for edit in dock.findChildren(QtWidgets.QTextEdit) + dock.findChildren(QtWidgets.QPlainTextEdit):
                texts.append(edit.toPlainText())
    return "\n".join(texts)


def use_doc(live, tag):
    made, err = live.c.tool("document_create", name=tag, pid=os.getpid())
    assert not err, made
    live.c.tool("session_attach", session_id=made["session_id"])
    live.made = made

    def activate(doc):
        import FoamGui
        App.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        FoamGui.Selection.clearSelection()
        return doc.Name
    live.gui(activate)


def fixture(live, kind):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="FBox", length=mm(20), width=mm(20), height=mm(20))
    live.ex("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(3), height=mm(30),
            position=[mm(10), mm(10), mm(-5)])
    live.ex("CAD.BOOLEAN.CUT", base="FBox", tool="Cyl", name="Holed")
    rim = live.gui(lambda doc: [i for i, e in enumerate(doc.getObject("Holed").Shape.Edges, 1)
                                if type(e.Curve).__name__ == "Circle" and e.BoundBox.ZMin > 19.9])
    live.ex("CAD.CHAMFER", base="Holed", edges=rim, distance=mm(1), name="Chamfer")
    if kind == "upstream":
        live.ex("CAD.FEATURE.EDIT", object="Cyl", property="Height", value=mm(10), on_failure="mark")
        live.ex("CAD.FEATURE.EDIT", object="Cyl", property="Height", value=mm(30), on_failure="mark")
    else:
        live.ex("CAD.FEATURE.EDIT", object="Chamfer", property="Size", value=mm(50), on_failure="mark")


def open_fix(live):
    def selected():
        import FoamGui
        return [o.Name for o in FoamGui.Selection.getSelection()] == ["Chamfer"]
    for _attempt in range(3):
        live.tree_select("Chamfer")
        if wait_for(lambda: live.gui(lambda doc: selected()), 3):
            break
    return live.open_tool("FoamCAD_FixFeature", wait_ms=1500)


def answer(live):
    """Pick the retry (the last choice) and OK, with the input tools; never Esc (BUG-3056)."""
    if not wait_for(lambda: any(d.get("objectName") == "FoamCADFixFeature" for d in live.ui().get("dialogs") or []),
                    10):
        return False
    live.c.tool("input_keys", widget="FoamCADFixFeature_value", keys=["End"], wait_ms=300)
    live.ptr(action="click", widget="FoamCADFixFeature", item="OK", wait_ms=1000)
    return wait_for(lambda: not live.ui().get("dialogs"), 10)


def dismiss(live):
    for _attempt in range(3):
        ds = live.ui().get("dialogs") or []
        if not ds:
            return True
        for d in ds:
            where = {"widget": d["objectName"]} if d.get("objectName") else {}
            live.ptr(action="click", item="Cancel", wait_ms=500, **where)
    return not live.ui().get("dialogs")


def bare(text):
    """A told line without its '[FoamCAD]' prefix and indent: the echo and a repeat differ only there."""
    return re.sub(r"^\[FoamCAD\]\s*", "", text).strip()


def case(live, lane, label, kind, want_said):
    report0 = len(live.gui(lambda doc: report_text()))
    use_doc(live, "L" + label)
    fixture(live, kind)
    said0 = len(SAID)
    open_fix(live)
    live.shot("%s-dialog" % label)
    if not lane.check(answer(live), "%s: the Fix Feature dialog is answered (retry, OK)" % label):
        lane.note("%s: cancelled: %s" % (label, dismiss(live)))
        return
    wait_for(lambda: any(want_said in t for _l, t in SAID[said0:]), 15)
    time.sleep(1.5)
    said = SAID[said0:]
    lane.note("%s: said %s" % (label, said))
    lane.check(any(want_said in t for _l, t in said), "%s: the GUI says '%s'" % (label, want_said), said)
    counts = Counter(bare(t) for _l, t in said if bare(t))
    repeated = {t: n for t, n in counts.items() if n > 1}
    lane.check(not repeated, "%s: each facade warning and outcome is told once (BUG-3065)" % label, repeated)
    added = live.gui(lambda doc: report_text())[report0:]
    failed = [ln for ln in added.splitlines() if "Reading failed" in ln]
    lane.check(not failed, "%s: no 'Reading failed' in the Report view (BUG-3066)" % label, failed[:3])
    copied = live.gui(lambda doc: (doc.copyObject(doc.getObject("Chamfer")).Name, len(doc.Objects)))
    added = live.gui(lambda doc: report_text())[report0:]
    failed = [ln for ln in added.splitlines() if "Reading failed" in ln]
    lane.check(not failed, "%s: copying the chamfer adds no 'Reading failed' (BUG-3066)" % label,
               "copy %s; %s" % (copied, failed[:3]))


def scenario(live, lane):
    live.gui(lambda doc: listen())
    for args in (("RetryUpstream", "upstream", "Chamfer repaired"), ("RetrySize", "size", "still fails")):
        try:
            case(live, lane, *args)
        except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the other still runs
            lane.check(False, "%s ran to its end" % args[0], "%s: %s" % (type(exc).__name__, exc))
            dismiss(live)
            live.esc_to_idle()


L.run(scenario, "bug3065_fix_feature_echo_p24_gui_check", timeout=600)
