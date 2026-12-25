# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-F, BUG-2876 (Low): the six native BIM buttons are registered at start-up with their own tooltips (live).

Baseline fault (PLAN-023 L6-014, changed by V2): BIM_Views, Arch_Axis, Arch_AxisSystem, BIM_Classification,
BIM_IfcProperties and BIM_IfcElements are registered only once the BIM tab has been opened; before that their
buttons are disabled with the generic "not available in the current context" tooltip even with a document open.

The window is left on the tab it starts on (the BIM tab is not opened) while the six commands are looked up, and
each ribbon button's enabled state and tooltip are read with ``input_probe``. Then Axis is clicked through
``input_pointer`` and must add one Axis in one undo step.

Run: python <gui_slot.py> <token> --runtime <letter> --script Test/bug2876_bim_native_startup_p24_gui_check.py --json <path>
"""
import html
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

import FoamGui as Gui  # noqa: E402
from Gui import tool_guidance  # noqa: E402

NATIVE = ("BIM_Views", "Arch_Axis", "Arch_AxisSystem", "BIM_Classification", "BIM_IfcProperties", "BIM_IfcElements")
GENERIC = "not available in the current context"


def _registered():
    out = {}
    for name in NATIVE:
        try:
            command = Gui.Command.get(name)
        except Exception:  # noqa: BLE001 - an unknown name raises in some builds
            command = None
        out[name] = str((command.getInfo() or {}).get("toolTip") or "") if command is not None else None
    return out


def _tab():
    from PySide import QtWidgets
    bar = Gui.getMainWindow().findChild(QtWidgets.QTabBar, "FoamCADRibbonTabs") or \
        Gui.getMainWindow().findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    if bar is None:
        return "?"
    return bar.tabText(bar.currentIndex())


def scenario(live, lane):
    start_tab = L.on_gui(_tab)
    lane.note("tab at start: %s" % start_tab)
    tips = {}
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        tips = L.on_gui(_registered)
        if all(v is not None for v in tips.values()):
            break
        time.sleep(1.0)
    lane.note("registered without opening the BIM tab: %s" % {k: v is not None for k, v in tips.items()})
    lane.check(L.on_gui(_tab) == start_tab and start_tab != "BIM", "the BIM tab was not opened", L.on_gui(_tab))
    for name in NATIVE:
        lane.check(tips.get(name) is not None, "%s is registered at start-up" % name)
    time.sleep(1.0)  # the ribbon re-reads its buttons on a 350 ms timer
    for name in NATIVE:
        probe, err = live.c.tool("input_probe", widget="FoamCADRibbon_" + name)
        widget = (probe or {}).get("widget") or {} if not err else {}
        tip = str(widget.get("toolTip") or widget.get("tooltip") or "")
        if not tip:
            tip = L.on_gui(lambda n=name: next((b.toolTip() for b in _buttons() if b._foamcad_action_name == n), ""))
        own = tips.get(name) or ""
        lane.note("%s: enabled=%s tip=%r" % (name, widget.get("enabled"), tip[:160]))
        lane.check(GENERIC not in tip, "%s: the tooltip is not the generic 'not available' text" % name, tip[:200])
        # PLAN-034 E0: a ribbon tip gives FoamCAD's own line on the tool where one is written, else the command's
        line = tool_guidance.purpose(name) or own
        lane.check(bool(own and line) and html.escape(line) in tip, "%s: the tooltip says what this tool does" % name,
                   "line %r, own %r" % (line[:120], own[:120]))

    before = live.gui(lambda doc: (len(doc.Objects), doc.UndoCount))
    live.open_tool("Arch_Axis", wait_ms=2000)
    live.esc_to_idle()
    after = live.gui(lambda doc: ([o.Name for o in doc.Objects if o.Name.startswith("Axis")], doc.UndoCount))
    lane.check(len(after[0]) == 1 and after[1] == before[1] + 1, "the Axis button adds one Axis in one undo step",
               "axes %s, undo %d -> %d" % (after[0], before[1], after[1]))


def _buttons():
    from PySide import QtWidgets
    return [b for b in Gui.getMainWindow().findChildren(QtWidgets.QToolButton) if hasattr(b, "_foamcad_action_name")]


L.run(scenario, "bug2876_bim_native_startup_p24_gui_check")
