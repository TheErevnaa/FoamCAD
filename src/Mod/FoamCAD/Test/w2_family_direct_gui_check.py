# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W2 N9-14a, the Pull / Move /
Pad / Pocket / Fillet family against the section 8.1 interaction contract.

Input route: real QTest input throughout (ribbon button clicks, canvas
clicks, keystrokes into the options fields, Ctrl+Z / Ctrl+Y on the canvas).
Where a step cannot be done with real input the check label says so
("API selection", "command call") and the route is listed in the summary.

Scenarios (each independent; a failed one does not stop the next):
  P1  Pull, face preselected, ribbon, typed distance, Enter: one undo step,
      exact volume, Ctrl+Z / Ctrl+Y.
  P2  Pull armed (nothing selected, ribbon, then face click), Done button.
  P3  Pull invalid distance: tool stays open, the panel explains, nothing
      changes; corrected value then commits (invalid-then-corrected).
  P4  Pull Esc order: popup, then the tool (D9: one Esc, typed value dropped);
      model unchanged.
  P5  Pull with Keep tool open (unticked after one click, OD-1): unticked a commit closes
      the panel, ticked the tool stays; two commits are two undo steps, never three.
  P6  Pull retarget: a second face click while the panel is open edits the
      body that is selected, no other body.
  M1  Move Face, preselected, Ctrl+Enter.
  M2  Move Body (ribbon drop-down), typed position, Enter.
  D1  Pad from a sketch picked in the canvas.
  D2  Pocket: solid face, then sketch ctrl-picked.
  F1  Fillet two edges, Done.
  F2  Fillet refusal (radius too large) names the failing edge (BUG-1462).
  F3  Fillet and Pad with nothing selected arm like Pull (entry both ways).
  S1  Save, close, reopen: the solids are the ones left by the scenarios.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import importlib.util
import json
import os
import random
import re
import sys
import tempfile
import time
import traceback
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]


def _campaign():
    spec = importlib.util.spec_from_file_location(
        "w2_critical_campaign", str(MODULE / "Distribution" / "critical_campaign.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["w2_critical_campaign"] = mod
    spec.loader.exec_module(mod)
    return mod


def main():
    sys.path.insert(0, str(MODULE))
    cc = _campaign()
    passed = failed = 0
    routes = []
    log = []

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        log.append({"label": label, "ok": bool(condition), "detail": str(detail)[:1500]})
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label,
                             (" -- " + str(detail)[:300]) if (detail and not condition) else ""), flush=True)
        return bool(condition)

    ses = cc.Session({"seed": 20261201})
    Q = ses.Q
    QT = ses.QtTest.QTest
    rng = random.Random(20261201)
    out = Path(os.environ.get("FOAMCAD_W2_OUT") or os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w2_family_direct_gui_check"))
    out.mkdir(parents=True, exist_ok=True)

    def plan(commit="enter", undo="ctrl_z"):
        return {"index": 0, "class": "W2", "task": "", "model_changing": True, "seed": 0,
                "commit_route": commit, "undo_route": undo, "settle": True}

    def absorb(rec, prefix):
        for c in rec.data["checks"]:
            check("%s: %s" % (prefix, c["name"]), c["ok"], c["detail"])

    only = {x.strip() for x in os.environ.get("FOAMCAD_W2_ONLY", "").split(",") if x.strip()}
    counter = [0]

    def scenario(name, fn, fresh=True):
        if only and name.split()[0] not in only:
            return
        rec = cc.Rec(plan())
        try:
            if fresh:
                counter[0] += 1
                ses.new_scene(counter[0])
                ses.install_history().reconcile(ses.doc, "w2 scene")
            fn(rec)
            absorb(rec, name)
        except cc.Invalid as exc:
            absorb(rec, name)
            check("%s: scenario reached its stage (harness, not product)" % name, False, "INVALID: %s" % exc)
        except Exception:  # noqa: BLE001
            absorb(rec, name)
            traceback.print_exc()
            check("%s: scenario completes without exception" % name, False, traceback.format_exc()[-300:])
        finally:
            try:
                ses.close_panel()
            except Exception:  # noqa: BLE001
                pass

    def top_face(spec):
        for i, pt, f in ses.visible_faces(spec["name"]):
            n = f.normalAt(0, 0)
            if n.z > 0.9:
                return i, pt, f
        raise cc.Invalid("no pickable +Z face on %s" % spec["name"])

    def dock_status(d):
        try:
            return d._foamcad_status.text()
        except Exception:  # noqa: BLE001
            return ""

    def same(a, b):
        return cc.match_solids(a["solids"], b["solids"], tol_rel=1e-9, tol_abs=1e-6, tol_bbox=1e-6)[0]

    def quiet_model(before, label, rec):
        now = ses.snapshot()
        rec.check("%s: model unchanged" % label, same(now, before))
        rec.check("%s: no undo step" % label, now["undo"] == before["undo"], "undo %d -> %d" % (before["undo"], now["undo"]))
        rec.check("%s: object list unchanged" % label, now["names"] == before["names"],
                  "%s vs %s" % (now["names"], before["names"]))

    def enter(rec, le):
        """Enter in *le*; the Keep tool open state at the commit is recorded for verify_commit (D14, BUG-4163)."""
        rec.data["route"]["keep_open"] = cc.keep_open(ses.dock())
        QT.keyClick(le, Q.Key_Return)

    def panel_follows_keep(rec, label):
        """PLAN-027 D14: after a commit the panel is open exactly when Keep tool open was ticked at the commit."""
        keep = rec.data["route"]["keep_open"]
        is_open = lambda: ses.dock() is not None and ses.dock().isVisible()  # noqa: E731
        ses.wait_for(lambda: is_open() == keep, 3.0)
        ses.wait(400)
        rec.check("%s: the panel follows Keep tool open after the commit (%s)"
                  % (label, "ticked: the tool stays open" if keep else "unticked: the panel closes"),
                  is_open() == keep, "panel %s" % ("open" if is_open() else "closed"))

    routes.append("scene per scenario: six boxes created through the facade, then fitAll (new document each time)")

    # ---- P1 -------------------------------------------------------------------
    def p1(rec):
        cc.a_pull(ses, rec, plan("enter", "ctrl_z"), random.Random(11))
    scenario("P1 Pull preselect + Enter", p1)

    # ---- P2 -------------------------------------------------------------------
    def p2(rec):
        cc.a_pull(ses, rec, plan("done", "ribbon"), random.Random(12), armed=True)
    scenario("P2 Pull armed + Done", p2)

    # ---- P3 invalid then corrected ---------------------------------------------
    def p3(rec):
        spec = ses.take_box(rng)
        i, pt, f = top_face(spec)
        h = spec["size"][2]
        before = ses.snapshot()
        ti = cc.box_before(ses, before, spec)
        ses.select_by_click([(spec["name"], "Face%d" % i, pt)])
        d = cc.open_tool(ses, rec, "FoamCAD_Pull", "Pull")
        le = ses.type_spin(ses.field(d, "distance"), -(h + 25.0))
        ses.wait(700)
        QT.keyClick(le, Q.Key_Return)
        ses.wait(1500)
        d2 = ses.dock()
        rec.check("invalid distance: the tool stays open", d2 is not None and d2.isVisible())
        quiet_model(before, "invalid distance", rec)
        text = dock_status(d2) if d2 is not None else ""
        rec.data["route"]["refusal_text"] = text
        rec.check("invalid distance: the panel explains (non-empty status: %r)" % text[:90], len(text.strip()) > 8)
        # corrected
        d2 = ses.wait_dock()
        le = ses.type_spin(ses.field(d2, "distance"), 4.0)
        ses.wait(700)
        vol, bbox = cc.pull_box(spec, 2, 1, 4.0)
        expected = cc.replace_target(before["solids"], ti, [cc.solid_entry(vol, bbox)])
        enter(rec, le)
        cc.verify_commit(ses, rec, plan(), before, expected, "corrected Pull")
        ses.retire(spec)
    scenario("P3 Pull invalid then corrected", p3)

    # ---- P4 Esc order -----------------------------------------------------------
    def p4(rec):
        spec = ses.take_box(rng)
        i, pt, f = top_face(spec)
        before = ses.snapshot()
        ses.select_by_click([(spec["name"], "Face%d" % i, pt)])
        d = cc.open_tool(ses, rec, "FoamCAD_Pull", "Pull")
        # 1. an open combo popup: Esc closes the popup only
        combo = ses.field(d, "result_policy")
        QT.mouseClick(combo, Q.LeftButton, Q.NoModifier, combo.rect().center())
        ses.wait(250)
        popup = ses.QtWidgets.QApplication.activePopupWidget()
        rec.check("Esc order: the Result popup opened by a real click", popup is not None)
        if popup is not None:
            QT.keyClick(popup, Q.Key_Escape)
            ses.wait(300)
            rec.check("Esc order: Esc closed the popup", ses.QtWidgets.QApplication.activePopupWidget() is None)
            rec.check("Esc order: Esc on a popup leaves the tool open", ses.dock() is not None and ses.dock().isVisible())
        # 2. a typed edit: Esc reverts the field, the tool stays
        w = ses.field(ses.wait_dock(), "distance")
        start = w.value()
        le = ses.type_spin(w, 6.0)
        ses.wait(700)
        rec.check("Esc order: the typed 6 is in the field before Esc", abs(w.value() - 6.0) < 1e-9, w.value())
        rec.check("Esc order: the typed 6 differs from the opening value %r" % start, abs(start - 6.0) > 1e-9)
        # PLAN-024 D9 (BUG-2960/3020; options_host escape()): one Esc closes the tool and drops the typed value,
        # 0 undo steps. The older two-step order (revert the field, then the tool) is gone.
        QT.keyClick(le, Q.Key_Escape)
        ses.wait(400)
        rec.check("Esc order: one Esc on a typed field closes the tool (D9)", ses.dock() is None or not ses.dock().isVisible())
        from Gui import toolmode
        rec.check("Esc order: no tool is left armed", toolmode.armed() is None, toolmode.armed())
        quiet_model(before, "Esc order: the typed value was not applied", rec)
    scenario("P4 Pull Esc order", p4)

    # ---- P5 keep open -----------------------------------------------------------
    def keep_box():
        dd = ses.dock()
        if dd is None:
            return None, None
        return dd, next((c for c in dd.findChildren(ses.QtWidgets.QCheckBox) if c.text() == "Keep tool open"), None)

    def p5(rec):
        spec = ses.take_box(rng)
        i, pt, f = top_face(spec)
        before = ses.snapshot()
        h = spec["size"][2]
        ses.select_by_click([(spec["name"], "Face%d" % i, pt)])
        d = cc.open_tool(ses, rec, "FoamCAD_Pull", "Pull")
        ses.wait(800)
        d, keep = keep_box()
        rec.check("Keep tool open checkbox is present", keep is not None)
        if keep is None:
            return
        # OD-1 (owner 2026-12-19, replaces D14's default): one click on the ribbon is one use, so the box opens unticked.
        # Unticked, a commit closes the panel; ticked, the tool stays.
        rec.check("Keep tool open: unticked after one click (OD-1)", not keep.isChecked())
        box_point = ses.QtCore.QPoint(10, keep.height() // 2)  # on the box; the widget is wider than its label, so its centre is not a hit (QCheckBox.hitButton)
        dock_id = id(d)
        QT.mouseClick(keep, Q.LeftButton, Q.NoModifier, box_point)
        ses.wait(500)
        d, keep = keep_box()
        rec.check("Keep tool open: a real click ticked it", keep is not None and keep.isChecked())
        QT.mouseClick(keep, Q.LeftButton, Q.NoModifier, box_point)
        ses.wait(500)
        d, keep = keep_box()
        rec.check("Keep tool open: same dock after the clicks (id %s -> %s)" % (dock_id, id(d)), d is not None and id(d) == dock_id)
        rec.check("Keep tool open: the real click unticked it", keep is not None and not keep.isChecked())
        le = ses.type_spin(ses.field(d, "distance"), 3.0)
        ses.wait(600)
        enter(rec, le)
        ses.wait_for(lambda: ses.doc.UndoCount == before["undo"] + 1, 8.0)
        ses.wait(600)
        rec.check("Keep tool open: first commit is one undo step (undo %d -> %d)" % (before["undo"], ses.doc.UndoCount),
                  ses.doc.UndoCount == before["undo"] + 1)
        panel_follows_keep(rec, "Keep tool open, unticked")
        ses.close_panel()

        def grown():
            return [e for e in ses.snapshot()["solids"]
                    if abs(e["bbox"][0] - spec["pos"][0]) < 1e-6 and abs(e["bbox"][1] - spec["pos"][1]) < 1e-6]

        here = grown()
        if len(here) != 1:
            raise cc.Invalid("the pulled body is not the one solid at the corner of the box: %s" % [e["name"] for e in here])
        name = here[0]["name"]
        top = next(((k, q) for k, q, face in ses.visible_faces(name) if face.normalAt(0, 0).z > 0.9), None)
        if top is None:
            raise cc.Invalid("no pickable +Z face on the pulled body %s" % name)
        ses.select_by_click([(name, "Face%d" % top[0], top[1])])
        d = cc.open_tool(ses, rec, "FoamCAD_Pull", "Pull")
        ses.wait(800)
        d, keep = keep_box()
        rec.check("Keep tool open: the tool opens with the box as it was left (unticked)", keep is not None and not keep.isChecked())
        if keep is None:
            return
        QT.mouseClick(keep, Q.LeftButton, Q.NoModifier, box_point)
        ses.wait(500)
        d, keep = keep_box()
        rec.check("Keep tool open: the real click ticked it", keep is not None and keep.isChecked())
        le = ses.type_spin(ses.field(d, "distance"), 2.0)
        ses.wait(600)
        enter(rec, le)
        ses.wait_for(lambda: ses.doc.UndoCount >= before["undo"] + 2, 8.0)
        ses.wait(800)
        rec.check("Keep tool open: second commit is exactly one more step, never a third (undo %d)" % ses.doc.UndoCount,
                  ses.doc.UndoCount == before["undo"] + 2)
        panel_follows_keep(rec, "Keep tool open, ticked")
        here = grown()
        top = here[0]["bbox"][5] if len(here) == 1 else None
        rec.check("Keep tool open: the body grew by 3 + 2 (top %s, wanted %.1f; box %s size %s)"
                  % (top, spec["pos"][2] + h + 5.0, spec["name"], spec["size"]),
                  top is not None and abs(top - (spec["pos"][2] + h + 5.0)) < 1e-6,
                  "solids at the corner of the box: %s" % [(e["name"], round(e["vol"], 2), [round(v, 2) for v in e["bbox"]]) for e in here])
        ses.close_panel()
        for _ in range(2):
            ses.undo("ctrl_z")
        rec.check("Keep tool open: two Ctrl+Z restore the original model", same(ses.snapshot(), before))
    scenario("P5 Pull keep tool open", p5)

    # ---- P6 retarget ------------------------------------------------------------
    def p6(rec):
        a, b = ses.pool[0], ses.pool[1]
        ia, pa, fa = top_face(a)
        ib, pb, fb = top_face(b)
        before = ses.snapshot()
        ses.select_by_click([(a["name"], "Face%d" % ia, pa)])
        d = cc.open_tool(ses, rec, "FoamCAD_Pull", "Pull")
        ses.click_canvas(pb)
        ses.wait(1200)
        sel = ses.selection()
        d = ses.wait_dock()
        rec.data["route"]["retarget_selection"] = sel
        rec.data["route"]["retarget_target_text"] = getattr(d, "_foamcad_target_text", "")
        le = ses.type_spin(ses.field(d, "distance"), 4.0)
        ses.wait(700)
        QT.keyClick(le, Q.Key_Return)
        ses.wait_for(lambda: ses.doc.UndoCount != before["undo"], 8.0)
        ses.wait(500)
        now = ses.snapshot()
        grown = [e["name"] for e, o in zip(now["solids"], before["solids"])
                 if e["name"] == o["name"] and abs(e["vol"] - o["vol"]) > 1e-3]
        grown += [e["name"] for e in now["solids"] if e["name"] not in {o["name"] for o in before["solids"]}]
        picked = {n for n, _ in sel}
        rec.check("Retarget: the commit changed exactly the body that was selected (selected %s, changed %s)"
                  % (sorted(picked), grown), len(grown) == 1 and set(grown) <= picked or
                  (len(grown) == 1 and grown[0] != a["name"] and b["name"] in picked))
        rec.check("Retarget: one undo step", ses.doc.UndoCount == before["undo"] + 1)
        ses.close_panel()
        ses.undo("ctrl_z")
        rec.check("Retarget: Ctrl+Z restores", same(ses.snapshot(), before))
    scenario("P6 Pull retarget", p6)

    # ---- M1 move face -----------------------------------------------------------
    def m1(rec):
        cc.a_move_or_offset(ses, rec, plan("ctrl_enter", "ribbon"), random.Random(21),
                            "FoamCAD_MoveFace", "Move", "Move face")
    scenario("M1 Move Face preselect + Ctrl+Enter", m1)

    # ---- M2 move body via the drop-down ------------------------------------------
    def menu_action(button_action, text, diag):
        """Open the ribbon tile's drop-down arrow by a real click and click the entry named *text*.

        A MenuButtonPopup press opens the menu in a nested event loop, so the entry is clicked from a
        timer that fires inside that loop."""
        btn = ses.ribbon_button(button_action)
        diag["menu_present"] = btn.menu() is not None
        if btn.menu() is None:
            return False
        QtC, QtW = ses.QtCore, ses.QtWidgets
        arrow = QtC.QPoint(btn.width() - 4, btn.height() // 2)
        try:
            opt = QtW.QStyleOptionToolButton()
            opt.initFrom(btn)
            opt.features = QtW.QStyleOptionToolButton.ToolButtonFeature.MenuButtonPopup
            rect = btn.style().subControlRect(QtW.QStyle.ComplexControl.CC_ToolButton, opt,
                                              QtW.QStyle.SubControl.SC_ToolButtonMenu, btn)
            if rect.isValid() and rect.width() > 0:
                arrow = rect.center()
            diag["arrow_rect"] = [rect.x(), rect.y(), rect.width(), rect.height()]
        except Exception as exc:  # noqa: BLE001
            diag["arrow_rect_error"] = repr(exc)[:120]
        diag["button_size"] = [btn.width(), btn.height()]
        diag["arrow_point"] = [arrow.x(), arrow.y()]
        state = {"popup": False, "clicked": False}

        def pick():
            pop = QtW.QApplication.activePopupWidget()
            state["popup"] = pop is not None
            if pop is None or not hasattr(pop, "actions"):
                return
            state["entries"] = [a.text() for a in pop.actions()]
            for act in pop.actions():
                if text.lower() in act.text().replace("&", "").lower():
                    QT.mouseClick(pop, Q.LeftButton, Q.NoModifier, pop.actionGeometry(act).center())
                    state["clicked"] = True
                    return
            QT.keyClick(pop, Q.Key_Escape)

        QtC.QTimer.singleShot(600, pick)
        QT.mouseClick(btn, Q.LeftButton, Q.NoModifier, arrow)
        ses.wait(500)
        diag.update(state)
        return state["clicked"]

    def m2(rec, undo_route="ctrl_z"):
        spec = ses.take_box(rng)
        i, pt, f = top_face(spec)
        before = ses.snapshot()
        ti = cc.box_before(ses, before, spec)
        ses.select_by_click([(spec["name"], "Face%d" % i, pt)])
        diag = {}
        ok = menu_action("FoamCAD_MoveFace", "Move Body", diag)
        rec.data["route"]["menu_diag"] = diag
        rec.data["route"]["move_body_entry"] = "ribbon drop-down click" if ok else "runCommand (drop-down not reachable)"
        routes.append("Move Body entry: " + rec.data["route"]["move_body_entry"])
        rec.check("Move Body is reachable from the Move drop-down by real clicks", ok, diag)
        if not ok:
            ses.Gui.runCommand("FoamCAD_DirectMoveBody", 0)
            ses.wait(400)
        d = ses.wait_dock()
        px = ses.field(d, "position_x")
        target = px.value() + 10.0
        le = ses.type_spin(px, target)
        ses.wait(700)
        e0 = before["solids"][ti]
        bbox = list(e0["bbox"])
        bbox[0] += 10.0
        bbox[3] += 10.0
        expected = cc.replace_target(before["solids"], ti, [cc.solid_entry(e0["vol"], bbox)])
        enter(rec, le)
        cc.verify_commit(ses, rec, plan("enter", undo_route), before, expected, "Move Body")
        ses.retire(spec)
    scenario("M2 Move Body typed X + Enter", m2)
    scenario("M3 Move Body typed X + Enter, ribbon Undo", lambda rec: m2(rec, "ribbon"))


    def m4(rec):
        """Armed entry of the drop-down tools: nothing selected, drop-down item, then the pick."""
        for label, parent, entry, kind in (("Move Body", "FoamCAD_MoveFace", "Move Body", "face"),
                                           ("Round Edge", "FoamCAD_Pull", "Round Edge", "edge")):
            ses.close_panel()
            spec = ses.take_box(rng)
            before = ses.snapshot()
            ses.Gui.Selection.clearSelection()
            ses.pump(10)
            diag = {}
            ok = menu_action(parent, entry, diag)
            rec.check("%s armed: reachable from its drop-down by real clicks" % label, ok, diag)
            if not ok:
                continue
            d = ses.dock()
            rec.check("%s armed: the tool is armed or its panel is open before any pick" % label,
                      (d is not None and d.isVisible()) or ses.Gui.Selection.getSelection() == [], "no armed state visible")
            if kind == "face":
                i, pt, f = top_face(spec)
                sub = "Face%d" % i
            else:
                edges = ses.visible_edges(spec["name"])
                if not edges:
                    raise cc.Invalid("no pickable edge")
                i, pt, e = edges[0]
                sub = "Edge%d" % i
            ses.QtTest.QTest.mouseMove(ses.canvas, pt)
            ses.wait(150)
            ses.click_canvas(pt)
            ses.wait(1200)
            d = ses.dock()
            rec.check("%s armed: the pick on %s.%s opens the panel" % (label, spec["name"], sub),
                      d is not None and d.isVisible() and bool(d._foamcad_fields), ses.selection())
            ses.press_esc()
            quiet_model(before, "%s armed then Esc" % label, rec)
            rec.check("%s armed: Esc closed the panel" % label, ses.dock() is None or not ses.dock().isVisible())
            ses.close_panel()
    scenario("M4 drop-down tools armed", m4)


    def m2probe(rec):
        """Diagnose the Move Body Ctrl+Z miss: what owns focus, and does a second Ctrl+Z or a click on the canvas help."""
        spec = ses.take_box(rng)
        i, pt, f = top_face(spec)
        before = ses.snapshot()
        ses.select_by_click([(spec["name"], "Face%d" % i, pt)])
        diag = {}
        ok = menu_action("FoamCAD_MoveFace", "Move Body", diag)
        if not ok:
            ses.Gui.runCommand("FoamCAD_DirectMoveBody", 0)
            ses.wait(400)
        d = ses.wait_dock()
        px = ses.field(d, "position_x")
        le = ses.type_spin(px, px.value() + 10.0)
        ses.wait(700)
        QT.keyClick(le, Q.Key_Return)
        okc, ms = ses.await_commit(before)
        rec.check("Move Body probe: committed", okc)
        ses.close_panel()
        ses.front()  # another program's window in front (a second session on the machine): no shortcut is heard
        probes = []
        for attempt in range(3):
            app = ses.QtWidgets.QApplication
            fw = app.focusWidget()
            info = {"attempt": attempt, "undo_before": ses.doc.UndoCount,
                    "focus": (fw.metaObject().className() + ":" + fw.objectName()) if fw is not None else None,
                    "active_window": app.activeWindow().objectName() if app.activeWindow() is not None else None,
                    "popup": app.activePopupWidget() is not None, "modal": app.activeModalWidget() is not None,
                    "std_undo_enabled": ses.action_enabled("Std_Undo"),
                    "dock_open": ses.dock() is not None and ses.dock().isVisible(),
                    "selection": ses.selection()}
            ses.canvas.setFocus(Q.OtherFocusReason)
            QT.keyClick(ses.canvas, Q.Key_Z, Q.ControlModifier)
            ses.wait_for(lambda: ses.doc.UndoCount != info["undo_before"], 3.0)
            info["undo_after"] = ses.doc.UndoCount
            probes.append(info)
            if info["undo_after"] != info["undo_before"]:
                break
            if attempt == 1:
                ses.click_canvas(ses.QtCore.QPoint(5, 5))
                ses.wait(300)
        rec.data["route"]["probes"] = probes
        rec.check("Move Body probe: the first Ctrl+Z on the canvas undoes it", probes[0]["undo_after"] != probes[0]["undo_before"],
                  json.dumps(probes))
    for _k in range(1, 5):
        scenario("M2P%d Move Body Ctrl+Z probe" % _k, m2probe)

    # ---- D1 / D2 Pad and Pocket ---------------------------------------------------
    def make_sketch(name, w, h, centre):
        r0 = _settled(ses.invoke("CAD.SKETCH.CONSTRAIN", name=name, width=ses.mm(w), height=ses.mm(h), plane="XY",
                        position=(ses.mm(0), ses.mm(0), ses.mm(0))))
        sk = ses.doc.getObject(r0.created[0].identifier)
        bb = sk.Shape.BoundBox
        cx, cy = (bb.XMin + bb.XMax) / 2, (bb.YMin + bb.YMax) / 2
        ses.doc.removeObject(sk.Name)
        r1 = _settled(ses.invoke("CAD.SKETCH.CONSTRAIN", name=name, width=ses.mm(w), height=ses.mm(h), plane="XY",
                        position=(ses.mm(centre[0] - cx), ses.mm(centre[1] - cy), ses.mm(centre[2]))))
        return r1.created[0].identifier

    def pick_sketch_edge(skname):
        sk = ses.doc.getObject(skname)
        for k, e in enumerate(sk.Shape.Edges, 1):
            a, b = e.FirstParameter, e.LastParameter
            for frac in (0.5, 0.3, 0.7):
                pt = ses.to_qt(e.valueAt(a + frac * (b - a)))
                info = ses.pick(pt)
                if info and info.get("Object") == skname:
                    return pt
        return None

    def d1(rec):
        sk = make_sketch("W2PadSk", 12, 12, (-60.0, 20.0, 0.0))
        ses.fit()
        before = ses.snapshot()
        pt = pick_sketch_edge(sk)
        ses.Gui.Selection.clearSelection()
        if pt is not None:
            ses.click_canvas(pt)
            route = "canvas click"
        else:
            ses.Gui.Selection.addSelection(ses.doc.Name, sk)
            route = "API selection (sketch edge not pickable)"
        routes.append("Pad profile selection: " + route)
        rec.check("Pad: the sketch is selected by %s" % route, any(n == sk for n, _ in ses.selection()), ses.selection())
        rec.check("Pad: selected by real canvas click", pt is not None)
        d = cc.open_tool(ses, rec, "FoamCAD_Pad", "Pad")
        le = ses.type_spin(ses.field(d, "length"), 9.0)
        ses.wait(800)
        enter(rec, le)
        ok, ms = ses.await_commit(before)
        rec.check("Pad: Enter commits within 10 s", ok)
        if ok:
            after = ses.snapshot()
            rec.check("Pad: one undo step", after["undo"] == before["undo"] + 1, "undo %d -> %d" % (before["undo"], after["undo"]))
            new = [e for e in after["solids"] if e["name"] not in {o["name"] for o in before["solids"]}]
            rec.check("Pad: one new solid of 12 x 12 x 9 = 1296 (got %s)" % [round(e["vol"], 3) for e in new],
                      len(new) == 1 and abs(new[0]["vol"] - 1296.0) < 0.5)
            panel_follows_keep(rec, "Pad")
            ses.close_panel()
            ses.undo("ctrl_z")
            rec.check("Pad: Ctrl+Z restores the model", same(ses.snapshot(), before))
            ses.redo("ctrl_y")
            ses.undo("ctrl_z")
    scenario("D1 Pad sketch pick + Enter", d1)

    def d3(rec):
        sk = make_sketch("W2PadSk3", 10, 10, (-60.0, 20.0, 0.0))
        ses.fit()
        before = ses.snapshot()
        pt = pick_sketch_edge(sk)
        if pt is None:
            raise cc.Invalid("sketch edge not pickable")
        ses.Gui.Selection.clearSelection()
        ses.click_canvas(pt)
        d = cc.open_tool(ses, rec, "FoamCAD_Pad", "Pad")
        ses.set_combo(ses.field(d, "end_condition"), "Up To Vertex")
        ses.wait(500)
        d = ses.wait_dock()
        le = ses.type_spin(ses.field(d, "up_to_offset"), 0.0)
        ses.wait(300)
        QT.keyClick(le, Q.Key_Return)
        ses.wait(1500)
        d2_ = ses.dock()
        rec.check("Pad invalid end condition: the tool stays open", d2_ is not None and d2_.isVisible())
        quiet_model(before, "Pad invalid end condition", rec)
        text = dock_status(d2_) if d2_ is not None else ""
        rec.check("Pad invalid end condition: the panel explains: %r" % text[:120], len(text.strip()) > 8, text)
        d2_ = ses.wait_dock()
        ses.set_combo(ses.field(d2_, "end_condition"), "Dimension")
        ses.wait(500)
        d2_ = ses.wait_dock()
        le = ses.type_spin(ses.field(d2_, "length"), 6.0)
        ses.wait(800)
        QT.keyClick(le, Q.Key_Return)
        ok, ms = ses.await_commit(before)
        rec.check("Pad corrected: Enter commits", ok)
        if ok:
            after = ses.snapshot()
            new = [e for e in after["solids"] if e["name"] not in {o["name"] for o in before["solids"]}]
            rec.check("Pad corrected: one new solid 10 x 10 x 6 = 600 (got %s)" % [round(e["vol"], 3) for e in new],
                      len(new) == 1 and abs(new[0]["vol"] - 600.0) < 0.5)
            rec.check("Pad corrected: one undo step", after["undo"] == before["undo"] + 1, "undo %d -> %d" % (before["undo"], after["undo"]))
    scenario("D3 Pad invalid then corrected", d3)

    def d2(rec):
        spec = ses.take_box(rng)
        w, h, z = spec["size"]
        cx, cy = spec["pos"][0] + w / 2.0, spec["pos"][1] + h / 2.0
        side = min(w, h) / 2.5
        sk = make_sketch("W2PocketSk", side, side, (cx, cy, spec["pos"][2] + z))
        ses.fit()
        before = ses.snapshot()
        ti = cc.box_before(ses, before, spec)
        i, pt, f = top_face(spec)
        # the face centre may be covered by the sketch's own pick; click the face near its corner
        u0, u1, v0, v1 = f.ParameterRange
        corner = None
        for fu, fv in ((0.1, 0.1), (0.9, 0.1), (0.1, 0.9), (0.9, 0.9), (0.5, 0.1), (0.5, 0.9), (0.1, 0.5), (0.9, 0.5), (0.2, 0.2), (0.8, 0.8)):
            cand = ses.to_qt(f.valueAt(u0 + fu * (u1 - u0), v0 + fv * (v1 - v0)))
            info = ses.pick(cand)
            if info and info.get("Object") == spec["name"] and info.get("Component") == "Face%d" % i:
                corner = cand
                break
        if corner is None:
            raise cc.Invalid("no point of the top face picks the face next to the sketch")
        spt = pick_sketch_edge(sk)
        ses.Gui.Selection.clearSelection()
        ses.click_canvas(corner)
        got = ses.selection()
        if spt is not None:
            ses.click_canvas(spt, ctrl=True)
        else:
            ses.Gui.Selection.addSelection(ses.doc.Name, sk)
        sel = ses.selection()
        routes.append("Pocket picks: solid face by canvas click (%s), sketch by %s" % (
            got, "ctrl+click" if spt is not None else "API selection"))
        rec.check("Pocket: solid and sketch are both selected (%s)" % sel,
                  any(n == spec["name"] for n, _ in sel) and any(n == sk for n, _ in sel))
        depth = min(4.0, z / 2.0)
        d = cc.open_tool(ses, rec, "FoamCAD_Pocket", "Pocket")
        le = ses.type_spin(ses.field(d, "depth"), depth)
        ses.wait(900)
        e0 = before["solids"][ti]
        expected = cc.replace_target(before["solids"], ti, [cc.solid_entry(e0["vol"] - side * side * depth, e0["bbox"])])
        enter(rec, le)
        cc.verify_commit(ses, rec, plan(), before, expected, "Pocket")
        ses.retire(spec)
    scenario("D2 Pocket solid + sketch + Enter", d2)

    # ---- F1 / F2 fillet ------------------------------------------------------------
    def f1(rec):
        cc.a_fillet(ses, rec, plan("done", "ctrl_z"), random.Random(31))
    scenario("F1 Fillet edges + Done", f1)

    def f2(rec):
        spec = ses.take_box(rng)
        edges = ses.visible_edges(spec["name"])
        if not edges:
            raise cc.Invalid("no pickable edge")
        i, pt, e = edges[0]
        before = ses.snapshot()
        ses.select_by_click([(spec["name"], "Edge%d" % i, pt)])
        d = cc.open_tool(ses, rec, "FoamCAD_Fillet", "Fillet")
        le = ses.type_spin(ses.field(d, "radius"), float(max(spec["size"]) * 3))
        ses.wait(900)
        QT.keyClick(le, Q.Key_Return)
        ses.wait(2500)
        d2_ = ses.dock()
        rec.check("Fillet refusal: the tool stays open", d2_ is not None and d2_.isVisible())
        quiet_model(before, "Fillet refusal", rec)
        text = dock_status(d2_) if d2_ is not None else ""
        rec.data["route"]["refusal_text"] = text
        rec.check("Fillet refusal names the failing edge (BUG-1462): %r" % text[:160], re.search(r"Edge%d(?!\d)" % i, text) is not None, text)
        ses.close_panel()
    scenario("F2 Fillet refusal", f2)

    # ---- F3 arming ---------------------------------------------------------------
    def f3(rec):
        for action, tool in (("FoamCAD_Fillet", "Fillet"), ("FoamCAD_Pad", "Pad"), ("FoamCAD_MoveFace", "Move Face")):
            before = ses.snapshot()
            ses.Gui.Selection.clearSelection()
            ses.pump(10)
            ses.close_panel()
            ses.click_ribbon(action)
            ses.wait(500)
            d = ses.dock()
            armed = d is not None and d.isVisible()
            rec.check("%s with nothing selected arms the tool (dock open) like Pull" % tool, armed,
                      "no dock; the command only prints a hint")
            if armed:
                ses.press_esc()
            quiet_model(before, tool + " armed", rec)
            ses.close_panel()
    scenario("F3 arming without selection", f3)

    # ---- S1 save / reopen ----------------------------------------------------------
    def s1(rec):
        cc.a_pull(ses, rec, plan("enter", "ctrl_z"), random.Random(41))  # ends committed (redone)
        before = ses.snapshot()
        path = str(out / "w2_family_direct_reopen.FCStd")
        ses.doc.saveAs(path)
        name = ses.doc.Name
        ses.Gui.Selection.clearSelection()
        ses.FoamApp.closeDocument(name)
        ses.doc = None
        doc = ses.FoamApp.openDocument(path)
        ses.doc = doc
        ses.FoamApp.setActiveDocument(doc.Name)
        ses.Gui.setActiveDocument(doc.Name)
        ses.view = ses.Gui.activeDocument().activeView()
        ses.wait(600)
        after = ses.snapshot()
        rec.check("Reopen: the same visible solids (%d)" % len(before["solids"]), same(after, before))
        rec.check("Reopen: valid solids", bool(after["solids"]) and all(e["valid"] for e in after["solids"]))
    scenario("S1 save and reopen", s1)

    try:
        if ses.doc is not None:
            ses.FoamApp.closeDocument(ses.doc.Name)
    except Exception:  # noqa: BLE001
        pass
    (out / "w2_family_direct_log.json").write_text(
        json.dumps({"routes": routes, "checks": log, "passed": passed, "failed": failed}, indent=1), encoding="utf-8")
    print("INPUT ROUTES: " + " | ".join(routes), flush=True)
    print("W2 FAMILY DIRECT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w2_family_direct_gui_check"):
    sys.exit(main())
