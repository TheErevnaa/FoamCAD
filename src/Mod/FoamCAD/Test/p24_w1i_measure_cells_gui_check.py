# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 1-I open cells (ledger T430, T431, T435, T436, T439): Measure tab analysis tools, GUI vs MCP (live).

* T430 Check Geometry (FoamCAD_PrepAnalyze, diff): select BoxA in the tree, open Check Geometry, Done; the report
  equals MCP PREP.ANALYZE with the same params, and the read-only analysis adds no undo step.
* T431 Faults (ui:analysis-faults, diff): clicking Faults shows the Inspect dock's fault view; its result equals MCP
  PREP.ANALYZE's findings for the same body.
* T435 Surface Quality (FoamCAD_SurfaceQuality, diff): the GUI hands over to Curvature Map (BUG-2860, lane 3-H);
  recorded with MCP PREP.ANALYZE surface_quality=["curvature"] for the same body.
* T436 Inspect Dock (ui:inspect-dock, gui): the button toggles the dock open and shut.
* T439 Current Selection (FoamCAD_QueryCurrentSelection, diff): with BoxA.Face6 picked the Inspect dock answers
  QUERY.CURRENT_SELECTION naming BoxA Face6; MCP is refused (BUG-2825, lane 4-B), recorded.
Reports are read (never driven) from Gui.commands.show_result_in_inspect and the Inspect dock's last result.
Run: python <gui_slot.py> <token> --runtime a --script Test/p24_w1i_measure_cells_gui_check.py --json <path>
"""
import json
import math
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

INSPECT = "FoamCADInspect"
CAPTURED = []


def install_spy(_doc):
    from Gui import commands

    original = commands.show_result_in_inspect

    def spy(title, result, summary=""):
        CAPTURED.append((title, receipt(result)))
        return original(title, result, summary)

    commands._p24_w1i_cells_show = original
    commands.show_result_in_inspect = spy


def remove_spy(_doc):
    from Gui import commands
    if hasattr(commands, "_p24_w1i_cells_show"):
        commands.show_result_in_inspect = commands._p24_w1i_cells_show


def plain(value):
    value = getattr(value, "value", value)
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, (int, float, str, bool)) or value is None:
        return value
    return str(value)


def receipt(result):
    if result is None:
        return None
    return {"status": str(getattr(result, "status", "")),
            "artifacts": {a.kind: plain(a.payload) for a in getattr(result, "artifacts", ())}}


def numbers_differ(a, b, path=""):
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            out += numbers_differ(a.get(k), b.get(k), path + "." + k)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            out += numbers_differ(x, y, "%s[%d]" % (path, i))
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        if not math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6):
            out.append("%s: %s vs %s" % (path, a, b))
    elif a != b:
        out.append("%s: %s vs %s" % (path, a, b))
    return out




def inspect_state(live):
    def read(_doc):
        import FoamGui
        from PySide import QtWidgets
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, INSPECT)
        if dock is None:
            return {"exists": False}
        result = getattr(dock, "_foamcad_result", None)
        selector = getattr(dock, "_foamcad_selector", None)
        header = getattr(dock, "_foamcad_header", None)
        return {"exists": True, "visible": dock.isVisible(),
                "query": selector.currentData() if selector is not None else None,
                "header": header.text()[:400] if header is not None else None,
                "status": str(getattr(result, "status", None)),
                "payload": plain(getattr(result, "payload", None))}
    return live.gui(read)


def clear_inspect_result(live):
    def clear(_doc):
        import FoamGui
        from PySide import QtWidgets
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, INSPECT)
        if dock is not None:
            dock._foamcad_result = None
    live.gui(clear)


def wait_inspect(live, limit=20.0):
    end = time.time() + limit
    state = inspect_state(live)
    while time.time() < end and state.get("status") in (None, "None"):
        live.ui()
        state = inspect_state(live)
    return state


def click_ui(live, key, wait_ms=1200):
    """A ribbon control whose action is ui:<key> (objectName FoamCADRibbon_ui_<key>)."""
    tab = live.ribbon["ui:" + key][0]
    live.tab(tab)
    return live.ptr(action="click", widget="FoamCADRibbon_ui_" + key, wait_ms=wait_ms)


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="BoxA", length=mm(40), width=mm(40), height=mm(40))
    live.ex("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(5), height=mm(20),
            position=[mm(80), mm(0), mm(0)])
    live.esc_to_idle()
    live.gui(install_spy)
    rows = {}
    try:
        # T430 Check Geometry
        live.select()
        live.tree_select("BoxA")
        live.open_tool("FoamCAD_PrepAnalyze", wait_ms=1500)
        fields = sorted(live.field_keys())
        undo0 = live.undo() or 0
        count = len(CAPTURED)
        live.commit("Done", wait_ms=3000)
        end = time.time() + 60
        while time.time() < end and len(CAPTURED) <= count:
            live.ui()
        gui = CAPTURED[count][1] if len(CAPTURED) > count else None
        live.esc_to_idle()
        ok, v = live.ex("PREP.ANALYZE", target="BoxA", interference=True)
        g = (gui or {}).get("artifacts") or {}
        m = {a.get("kind"): a.get("payload") for a in (v or {}).get("artifacts") or []}
        d = numbers_differ(g, m)
        rows["T430"] = {"gui": g, "mcp": m, "diff": d, "fields": fields}
        m_t430 = m
        lane.check(gui is not None and ok and not d, "T430 Check Geometry: the GUI report equals MCP PREP.ANALYZE "
                                                     "target=BoxA interference=true", d[:10] or str(v)[:200])
        lane.check((live.undo() or 0) == undo0, "T430 Check Geometry adds no undo step (%s -> %s)"
                   % (undo0, live.undo()))

        # T431 Faults
        live.select()
        live.tree_select("BoxA")
        clear_inspect_result(live)
        out, err = click_ui(live, "analysis-faults")
        state = wait_inspect(live)
        live.shot("T431-faults")
        rows["T431"] = {"click": out, "inspect": state, "mcp_findings": (m.get("analysis") or m)}
        lane.note("T431 Faults: inspect=%s" % json.dumps(state, default=str)[:600])
        # The fault view writes its answer in the dock header ("Geometry Faults / N finding(s) on M checked body");
        # it is not a query result, so the dock's last query result stays empty.
        header = str(state.get("header") or "")
        shown = re.search(r"(\d+) finding\(s\) on (\d+) checked bod", header)
        mcp_count = len(((m_t430.get("diagnosis") or {}).get("findings")) or [])
        lane.check(not err and state.get("visible") and header.startswith("Geometry Faults") and shown is not None
                   and int(shown.group(1)) == mcp_count and int(shown.group(2)) == 1,
                   "T431 Faults: the click shows the Inspect dock's fault view for BoxA, with the findings MCP "
                   "PREP.ANALYZE reports (%d)" % mcp_count, header[:300])

        # T435 Surface Quality
        live.esc_to_idle()
        live.select()
        live.tree_select("Cyl")
        live.open_tool("FoamCAD_SurfaceQuality", wait_ms=1500)
        sq_fields = sorted(live.field_keys())
        live.commit("Done", wait_ms=2500)
        after = live.panel()
        live.esc_to_idle()  # the hand-over panel (Curvature Map) holds the document: MCP would be BUSY_DOCUMENT
        ok, v = live.ex("PREP.ANALYZE", target="Cyl", surface_quality=["curvature"])
        rows["T435"] = {"fields": sq_fields, "after_done_panel": after.get("title"), "mcp_ok": ok,
                        "mcp": str(v)[:800]}
        lane.note("T435 Surface Quality: fields %s; Done opens %r; MCP PREP.ANALYZE surface_quality ok=%s"
                  % (sq_fields, after.get("title"), ok))
        lane.check(ok, "T435: MCP PREP.ANALYZE target=Cyl surface_quality=[curvature] answers", str(v)[:200])
        live.esc_to_idle()

        # T436 Inspect Dock toggles
        live.esc_to_idle()
        first = inspect_state(live).get("visible")
        click_ui(live, "inspect-dock")
        second = inspect_state(live).get("visible")
        click_ui(live, "inspect-dock")
        third = inspect_state(live).get("visible")
        rows["T436"] = [first, second, third]
        lane.check(second is (not first) and third is first,
                   "T436 Inspect Dock: the button toggles the dock (visible %s -> %s -> %s)" % (first, second, third))

        # T439 Current Selection
        live.select("BoxA.Face6")
        clear_inspect_result(live)
        live.open_tool("FoamCAD_QueryCurrentSelection", wait_ms=1500)
        state = wait_inspect(live)
        live.shot("T439-current-selection")
        value, error = live.c.tool("query", query_id="QUERY.CURRENT_SELECTION", params={})
        rows["T439"] = {"inspect": state, "mcp": value, "mcp_error": error}
        text = json.dumps(state.get("payload"), default=str)
        lane.check(state.get("visible") and state.get("query") == "QUERY.CURRENT_SELECTION"
                   and "BoxA" in text and "Face6" in text,
                   "T439 Current Selection: the Inspect dock answers with BoxA Face6",
                   json.dumps(state, default=str)[:400])
        lane.note("T439 MCP QUERY.CURRENT_SELECTION: error=%s %s (BUG-2825, lane 4-B)"
                  % (error, json.dumps(value, default=str)[:300]))
    finally:
        live.gui(remove_spy)
        (live.folder / "cells.json").write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")


L.run(scenario, "p24_w1i_measure_cells_gui_check")
