# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-D live check: Delete Face next to an opening (BUG-2776), Fix All's pointer (BUG-2775), the analysis
timer after close (BUG-2849) and Fix Inexact Edges on a genuinely inexact body (A4-asmsurf `diff` cell).

Real picks through the MCP input tools: the face to delete is clicked in the 3D view (probed first), bodies are
picked on their Structure row. Delete Face and Fix Inexact Edges run on the fixture alone and on a multi-body
document, each commit replayed over MCP in a fresh document and compared with ``harness/route_diff``. Fix All's
refusal is compared with the MCP refusal. The timer case edits a field of Curve Analysis and closes the panel within
the 400 ms reading delay, by keys (Escape) and atomically on the GUI thread (the audit's route), and records any
exception a late reading raises.

Run: python <integration>/Distribution/gui_slot.py <token> --runtime <letter> --script Test/p24_w1d_rework_gui_check.py
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["P24_W1C_IMPORT_ONLY"] = "1"
import p24_live  # noqa: E402
from p24_live import on_gui  # noqa: E402
import p24_w1c_surface_gui_check as w1c  # noqa: E402
from p24_w1c_surface_gui_check import Run, fx_boxes, fx_rect  # noqa: E402
import FoamApp as App  # noqa: E402


def fx_open_box(doc):
    import Part
    box = Part.makeBox(10, 10, 10)
    o = doc.addObject("Part::Feature", "OpenBox")
    o.Shape = Part.Shell([f for f in box.Faces if not f.BoundBox.ZMin > 9.999])


def fx_inflated(doc):
    import Part
    box = Part.makeBox(100, 60, 40)
    limits = Part.ShapeFix.ShapeTolerance()
    for e in box.Edges:
        limits.setTolerance(e, 5.0)
    for v in box.Vertexes:
        limits.setTolerance(v, 5.0)
    o = doc.addObject("Part::Feature", "Inflated")
    o.Shape = box


def click_face(run, obj, point, nudge):
    """Click the face of *obj* through model *point* (probed first); the probed sub-element or None."""
    hit = None
    for k in range(6):
        p = [point[i] + nudge[i] * 0.3 * k for i in range(3)]
        hit = (run.c.tool("input_probe", point=p)[0].get("view") or {}).get("hit") or {}
        if hit.get("object") == obj and str(hit.get("sub_element", "")).startswith("Face"):
            run.c.tool("input_pointer", action="click", point=p, wait_ms=600)
            return hit.get("sub_element")
    run.lane.note("no face of %s under %s: last probe %s" % (obj, point, hit))
    return None


def press(run, key):
    """Press *key*; again only when the call did not deliver it.

    BUG-3247: ``activated_window`` says the tools made the window active before the key, not that the key was
    lost (the key is delivered after the activation has held); pressing again on it sent a second Return."""
    sent = run.c.tool("input_keys", keys=[key], wait_ms=1500)[0] or {}
    if not sent.get("completed"):
        run.lane.note("%s was not delivered (%s); pressed again" % (key, sent.get("note") or sent.get("error")))
        time.sleep(0.3)
        sent = run.c.tool("input_keys", keys=[key], wait_ms=1500)[0] or {}
    return sent


def settle(run, seconds=20.0):
    """The panel state once its background preview has answered (status no longer RUNNING)."""
    end = time.monotonic() + seconds
    st = run.state()
    while time.monotonic() < end and str(st["status"] or "").startswith("RUNNING"):
        time.sleep(0.5)
        st = run.state()
    return st


def choose(run, key, label):
    """Pick *label* in the choice field *key*: click the box (its list opens), then the entry; True once it shows.

    BUG-3247: when another window takes the activation, the platform closes the list that just opened, and the
    entry click finds none open. The list is opened again; keys are never sent instead, since a Return with no
    list open reaches the panel and commits it with the value it still shows."""
    live = run.live
    for _ in range(4):
        if str((live.field(key) or {}).get("value")) == label:
            return True
        p = live.panel()
        x, y, w, h = live.field(key, p)["rect"]
        live.ptr(action="click", widget=p.get("objectName") or "FoamCADOptions",
                 point=[x + min(w // 2, 30), y + h // 2], wait_ms=500)
        v, err = live.ptr(action="click", item=label, wait_ms=800)
        if err:
            run.lane.note("choice entry %s not clicked (%s); opening the list again"
                          % (label, (v or {}).get("message", v) if isinstance(v, dict) else v))
            time.sleep(0.3)
    return str((live.field(key) or {}).get("value")) == label


def mcp_refusal(run, op, params):
    rev = run.c.tool("session_status")[0]["revision"]
    from foamcad.agent.codec import encode
    value, err = run.c.tool("session_execute", operation_id=op, expected_revision=rev, params=encode(params))
    return value, err


# ------------------------------------------------------------------------------------------------- cases

def delete_face_case(run, lane, multi):
    label = "Delete Face next to the opening%s" % (" (multi-body)" if multi else "")
    fixtures = [fx_open_box] + ([fx_boxes] if multi else [])
    run.fresh("D", fixtures)
    run.c.tool("view_set", camera="front", fit="all")
    run.esc_presses()
    sub = click_face(run, "OpenBox", (5, 0, 5), (0.1, 0, 0.1))
    # MCP first: with the panel open the document is busy (BUSY_DOCUMENT), by design
    mcp, err = mcp_refusal(run, "CAD.SURFACE.DELETE_FACE", {"delete": ["OpenBox.%s" % sub]})
    run.open_tool("FoamCAD_SurfaceDeleteFace")
    time.sleep(1.0)
    st = settle(run)
    if not lane.check(st["open"] and sub, "%s: the panel opens on the clicked face %s" % (label, sub),
                      st["selection"]):
        return
    if (st["values"] or {}).get("patch") != "Auto":  # the form remembers the last choice (a run left None)
        lane.note("%s: the panel opened with Patch %s (remembered); choosing Auto" % (label, st["values"]))
        lane.check(choose(run, "patch", "Auto"), "%s: Patch set to Auto from the GUI" % label, run.state()["values"])
        time.sleep(1.0)
        st = settle(run)
    status = st["status"] or ""
    lane.check("already has" in status and "patch='none'" in status and "not a closed loop" not in status,
               "%s: the preview says why Auto cannot patch (the opening joins the existing one)" % label, status)
    run.live.shot(label.replace(" ", "_") + "-auto")
    # Enter on Auto: refused, no undo step, the panel stays with the reason
    undo0 = st["undo"]
    press(run, "Return")
    st2 = settle(run)
    lane.check(st2["undo"] == undo0 and st2["open"] and "already has" in (st2["status"] or ""),
               "%s: Enter on Auto is refused with the reason, no undo step" % label,
               {"undo": [undo0, st2["undo"]], "status": st2["status"]})
    text = json.dumps(mcp, default=str)
    lane.check("already has" in text and "patch='none'" in text,
               "%s: MCP (before the panel opened) gives the same refusal" % label, text[:400])
    # patch = none: delete without patching
    choose(run, "patch", "None (leave open)")
    time.sleep(1.5)
    settle(run)
    st3 = run.state()
    lane.check((st3["values"] or {}).get("patch") == "None (leave open)", "%s: Patch set to None (leave open)" % label,
               st3["values"])

    def geo_ok(g):
        lane.check(g["faces"] == 4 and g["solids"] == 0, "%s: patch none leaves the 4 other faces" % label, g)
    commits, _new = run.enter_commit(label, geo_ok)
    run.route(label, commits, fixtures)


def fix_all_case(run, lane):
    label = "Fix All on a box missing one face"
    run.fresh("FA", [fx_open_box])
    run.esc_presses()
    run.tree_pick("OpenBox")
    run.open_tool("FoamCAD_RepairFixAll")
    time.sleep(1.0)
    st = run.state()
    if not lane.check(st["open"], "%s: the panel opens" % label, st):
        return
    # the form remembers the last values typed (a run left 1.01 mm): type the defaults the refusal is about
    run.live.set_field("tolerance", "0.01", then="Tab")
    run.live.set_field("max_deviation", "0.1", then="Tab")
    time.sleep(0.8)
    lane.note("%s: values before Done %s" % (label, run.state()["values"]))
    run.live.commit("Done", wait_ms=4000)
    end = time.monotonic() + 30
    st2 = run.state()
    while time.monotonic() < end and "Fill All Holes" not in (st2["status"] or "") and st2["undo"] == st["undo"]:
        time.sleep(0.5)
        st2 = run.state()
    run.live.shot(label.replace(" ", "_") + "-refused")
    lane.check(st2["undo"] == st["undo"] and "Fill All Holes" in (st2["status"] or ""),
               "%s: refused, no undo step, the reason names Repair > Fill All Holes" % label,
               {"undo": [st["undo"], st2["undo"]], "status": st2["status"]})
    mcp, err = mcp_refusal(run, "PREP.FIX", {"target": "OpenBox", "refuse_unchanged": True})
    text = json.dumps(mcp, default=str)
    lane.check("Fill All Holes" in text and "PREP.FILL_HOLES" in text, "%s: MCP refusal names it too" % label,
               text[:400])
    run.rows.append({"case": label, "gui_status": st2["status"], "mcp": text[:600]})
    presses = run.esc_presses()
    lane.check(presses == 1, "%s: Esc closes in one press" % label, presses)


def inexact_case(run, lane, multi):
    label = "Fix Inexact Edges on a 5 mm-tolerance box%s" % (" (multi-body)" if multi else "")
    fixtures = [fx_inflated] + ([fx_boxes] if multi else [])
    run.fresh("I", fixtures)
    tol = on_gui(lambda: App.getDocument(run.doc).getObject("Inflated").Shape.getTolerance(1))
    lane.check(tol >= 5.0, "%s: fixture largest tolerance 5 mm" % label, tol)
    run.esc_presses()
    run.tree_pick("Inflated")
    run.open_tool("FoamCAD_PrepFixInexactEdges")
    time.sleep(1.5)
    st = run.state()
    if not lane.check(st["open"], "%s: the panel opens" % label, st):
        return

    def geo_ok(g):
        lane.check(g["solids"] == 1 and abs(g["volume"] - 240000.0) < 1e-6, "%s: one solid, volume kept" % label, g)
    commits, new = run.enter_commit(label, geo_ok, tree_fallback="Done")
    if new:
        tol2 = on_gui(lambda: App.getDocument(run.doc).getObject(new[-1]).Shape.getTolerance(1))
        lane.check(tol2 < 1e-6, "%s: largest tolerance after %.2e" % (label, tol2), tol2)
    run.route(label, commits, fixtures)


def timer_case(run, lane):
    """BUG-2849: an edit then a close within the 400 ms reading delay raises nothing later."""
    label = "Curve Analysis reading after close"
    caught = []

    def hook_on():
        previous = sys.excepthook

        def hook(kind, value, tb):
            caught.append("%s: %s" % (kind.__name__, value))
            previous(kind, value, tb)
        sys.excepthook = hook
        return previous
    previous = on_gui(hook_on)
    try:
        for route in ("keys", "atomic"):
            run.fresh("T", [fx_rect])
            run.esc_presses()
            run.click_edge("Rect", (10, 0, 0), (0, -1, 0))
            run.open_tool("FoamCAD_CurveAnalysis")
            time.sleep(2.0)
            st = run.state()
            if not lane.check(st["open"], "%s (%s): the panel opens on the picked edge" % (label, route), st):
                continue
            before = len(caught)
            if route == "keys":
                run.live.set_field("samples", "65", then=None)
                run.c.tool("input_keys", keys=["Escape"], wait_ms=100)
                time.sleep(0.2)
                if run.state()["open"]:  # the first Esc left the spin box edit; recorded, the panel then closed
                    presses = run.esc_presses()
                    lane.note("%s (keys): the panel stayed open after one Esc in the edited field; %s more press(es)"
                              % (label, presses))
            else:
                def edit_then_close():
                    from Gui.options_host import _find, _retire
                    dock = _find()
                    timer = dock._foamcad_live_timer
                    widget = dock._foamcad_fields["samples"][0]
                    widget.setValue(widget.value() + 1)
                    active = timer.isActive()
                    _retire(dock)
                    # The reading falls due before the retired dock is deleted (the audit's case): fire it now.
                    timer.timeout.emit()
                    return active
                active = on_gui(edit_then_close)
                lane.note("%s (atomic): reading due at close: %s; fired after the close" % (label, active))
            time.sleep(1.5)
            after = run.state()
            new = caught[before:]
            lane.check(not after["open"] and not new,
                       "%s (%s): panel closed, no late reading raised" % (label, route), new or after["open"])
            run.rows.append({"case": "%s (%s)" % (label, route), "exceptions": new, "open": after["open"]})
    finally:
        on_gui(lambda: setattr(sys, "excepthook", previous))


def scenario(live, lane):
    w1c.RECORDER.install()
    run = Run(live, lane)
    try:
        for step in (lambda: delete_face_case(run, lane, False), lambda: delete_face_case(run, lane, True),
                     lambda: fix_all_case(run, lane),
                     lambda: inexact_case(run, lane, False), lambda: inexact_case(run, lane, True),
                     lambda: timer_case(run, lane)):
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - one case failing must not hide the others
                import traceback
                traceback.print_exc()
                lane.check(False, "case ran to its end", "%s: %s" % (type(exc).__name__, exc))
                try:
                    run.esc_presses()
                except Exception:  # noqa: BLE001
                    pass
    finally:
        w1c.RECORDER.uninstall()
        try:
            run.esc_presses()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        (Path(live.folder) / "rows.json").write_text(json.dumps(run.rows, indent=1, default=str), encoding="utf-8")


if not os.environ.get("P24_W1D_IMPORT_ONLY"):  # BUG-3247: W6/E2/diag reproducer imports choose() from here
    p24_live.run(scenario, "p24_w1d_rework_gui_check", timeout=880)
