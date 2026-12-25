# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane VC, BUG-3225 / BUG-3236 / BUG-3237: a kept-open options panel holds the document against an agent's
change only while it holds a typed edit (options_host `_foamcad_pending_edit`, agent_session.panel_holds_document).

Steps (input tools only; fixtures and the agent's changes over MCP):
1. Pull on Box1's top face, "Keep tool open" ticked by hand (OD-1, owner 2026-12-19, replaces D9 C14: one click on the
   ribbon is one use): type a distance, Enter commits one undo step and the tool stays open.
2. With nothing typed since, MCP DIRECT.PULL.PLANAR on Box2 commits (one undo step, no BUSY_DOCUMENT).
3. BUG-3237: the idle panel then reads the agent's change back: it opens again on the same target and is not
   left saying the model changed (stale, "Reopen this tool").
4. Type a distance and leave it pending (Tab only accepts): MCP DIRECT.PULL.PLANAR is refused BUSY_DOCUMENT
   (reason tool_panel_open) with no undo step, and the panel keeps the typed value.
5. Esc closes the tool with no undo step.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def refusal(reply):
    if not isinstance(reply, dict):
        return str(reply)[:300]
    return "%s %s" % (reply.get("status"), str((reply.get("errors") or [""])[0])[:300])


def panel_state(_doc):
    """The open options panel's status line, preview state and pending flag (GUI thread)."""
    from Gui.options_host import _find
    dock = _find()
    if dock is None or not dock.isVisible():
        return {"open": False}
    status = getattr(dock, "_foamcad_status", None)
    state = getattr(dock, "_foamcad_preview_state", None)
    pending = getattr(dock, "_foamcad_pending_edit", None)
    return {"open": True, "tool": getattr(dock, "_foamcad_tool_id", None),
            "status": status.text() if status is not None else None,
            "state": state() if callable(state) else None,
            "pending": pending() if callable(pending) else None,
            "target": str(dock._foamcad_target()) if callable(getattr(dock, "_foamcad_target", None)) else None,
            "values": {k: str(v) for k, v in (dock._foamcad_values() or {}).items()}
            if callable(getattr(dock, "_foamcad_values", None)) else {}}


def wait_undo(live, target, seconds=30.0):
    end = time.monotonic() + seconds
    while (live.undo() or 0) < target and time.monotonic() < end:
        time.sleep(0.3)
    return live.undo() or 0


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box1", length=mm(20), width=mm(20), height=mm(20))
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box2", length=mm(20), width=mm(20), height=mm(20),
            position=[mm(100), mm(0), mm(0)])
    live.esc_to_idle()
    live.select("Box1.Face6")
    live.open_tool("FoamCAD_Pull")
    lane.check(live.keep_open() is False, "Pull opens with Keep tool open unticked after one click (OD-1)", str(live.keep_open()))
    live.ptr(action="click", widget="FoamCADOptions", item="Keep tool open", wait_ms=500)
    lane.check(live.keep_open() is True, "a click ticks Keep tool open", str(live.keep_open()))
    u0 = live.undo() or 0
    live.set_field("distance", "5 mm", then="Return")
    u1 = wait_undo(live, u0 + 1)
    time.sleep(1.0)  # the kept-open form re-opens on the result
    lane.check(u1 == u0 + 1, "Enter commits the Pull as one undo step", "undo %s -> %s" % (u0, u1))
    idle = live.gui(panel_state)
    lane.note("after Enter: %s" % idle)
    lane.check(idle.get("open") and idle.get("pending") is False,
               "the kept-open Pull panel is open with no pending edit after Enter", str(idle))

    ok, v = live.ex("DIRECT.PULL.PLANAR", base="Box2", faces=[6], distance=mm(5))
    u2 = wait_undo(live, u1 + 1)
    lane.check(ok and u2 == u1 + 1, "BUG-3225: MCP DIRECT.PULL.PLANAR commits beside the idle kept-open Pull panel",
               "%s; undo %s -> %s" % (refusal(v), u1, u2))
    time.sleep(1.5)
    after = live.gui(panel_state)
    lane.note("after the agent's change: %s" % after)
    status = str(after.get("status") or "")
    lane.check(after.get("open") and after.get("state") != "stale" and "Reopen this tool" not in status
               and after.get("target") == idle.get("target"),
               "BUG-3237: the idle panel reads the agent's change back: open again on its target, not left stale",
               "target after Enter %s; now %s" % (idle.get("target"), after),
               )

    live.set_field("distance", "7 mm", then="Tab")
    pending = live.gui(panel_state)
    lane.note("typed 7 mm: %s" % pending)
    u3 = live.undo() or 0
    ok, v = live.ex("DIRECT.PULL.PLANAR", base="Box2", faces=[6], distance=mm(3))
    error = ((v or {}).get("errors") or [{}])[0] if isinstance(v, dict) else {}
    time.sleep(0.5)
    lane.check(not ok and error.get("code") == "BUSY_DOCUMENT"
               and (error.get("details") or {}).get("reason") == "tool_panel_open" and (live.undo() or 0) == u3,
               "BUG-3225: MCP DIRECT.PULL.PLANAR is refused BUSY_DOCUMENT while the Pull panel holds a typed edit",
               refusal(v))
    held = live.gui(panel_state)
    lane.check(held.get("open") and held.get("pending") is True,
               "the refused change leaves the Pull panel open with its typed edit", str(held))
    esc = live.esc_to_idle()
    lane.check(esc is not None and (live.undo() or 0) == u3, "Esc closes the tool with no undo step",
               "presses %s, undo %s -> %s" % (esc, u3, live.undo()))
    missed = live.__dict__.get("missed") or []
    lane.check(not missed, "every typed field took the input", str(missed))


L.run(scenario, "p24_w4vc_panel_hold_gui_check")
