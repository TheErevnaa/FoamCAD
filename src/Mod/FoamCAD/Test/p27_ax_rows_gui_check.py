# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check, PLAN-027 step 6 lane AX. Every pick is a click in the view at the pixel where the element is drawn
(lane AV's replay_common.view_pick); values, Enter and Esc go through the product's own key injection (input_keys).

- BUG-4133 / BUG-3759 (Fillet): ShellSmall Edge8 picked in the view, Fillet, 0.05 typed, Enter. The kernel's blend never
  returns on this edge below r0.1, so the fillet must be refused in plain words within its run limit (10 s + 0.1 s a
  face) with nothing changed; a second try is stopped by Esc within a few seconds; r0.1 still commits one undo step.
- BUG-3879 (Up to): K07_fused_r90 Face3 picked, P, the Up to field's Pick, Face8 clicked, Enter with the view focused:
  DIRECT.PULL.UP_TO commits one undo step and Face3 reaches z 40 (no inside/outside refusal on this sound body).
- BUG-4136 (Pattern): Pattern armed, K01 Face6 clicked, K02 Face3 Ctrl+clicked, Enter in the view, then Enter in the
  panel's focused field as its hint asks: one undo step without Done. BUG-4243 (lead ruling Q-A1 (b)): a face
  Ctrl-picked on another body patterns that body too, so this is the many-body form's one CAD.BATCH (K01 and K02
  each patterned), not a CAD.PATTERN with K02's face as Up to. BUG-4304: the Enter sent to the view reaches it.

Fixtures are copies (AX_SMALL, AX_BODIES). Run: python Distribution/gui_evidence.py --script Test/p27_ax_rows_gui_check.py
(the session record is the result). AX_SECTIONS picks sections (Fillet,UpTo,UpToRefused,Pattern).
"""
import os
import shutil
import sys
import tempfile
import time
import traceback

PASS = FAIL = 0
REPLAYS = os.environ.get("AX_REPLAYS", r"N:\FoamCAD\Plan\artifacts\plan-027-20261124\replays")
SMALL = os.environ.get("AX_SMALL", r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\sessions\w3-M4\small.FCStd")
BODIES = os.environ.get("AX_BODIES", r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\fixtures\bodies.foamcad")
SECTIONS = os.environ.get("AX_SECTIONS", "Fillet,UpTo,UpToRefused,Pattern").split(",")


def check(condition, label, detail=""):
    global PASS, FAIL
    PASS += int(bool(condition))
    FAIL += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""))
    sys.stdout.flush()


def say(*parts):
    print("    AX:", *parts, flush=True)


def main():
    if REPLAYS not in sys.path:
        sys.path.insert(0, REPLAYS)
    import FoamApp
    import FoamGui as Gui
    import replay_common as RC
    import replay_av_rows as AV
    from job_wait import jobs_idle, wait_idle

    folder = tempfile.mkdtemp(prefix="p27ax_")
    opened = []

    def open_copy(path):
        target = os.path.join(folder, "%d_%s" % (len(opened), os.path.basename(path)))
        shutil.copyfile(path, target)
        doc = FoamApp.openDocument(target)
        FoamApp.setActiveDocument(doc.Name)
        Gui.setActiveDocument(doc.Name)
        opened.append(doc.Name)
        RC.pump(1500)
        wait_idle(60.0)
        return doc

    def close_tool(doc):
        dock = AV._dock(ms=200)
        if dock is not None:
            AV._esc(doc)
            RC.pump(400)
        RC.close_dock(AV._dock(ms=200))
        Gui.Selection.clearSelection()
        RC.pump(300)

    def section(name, body):
        if name not in SECTIONS:
            print("section %s skipped (AX_SECTIONS)" % name)
            return
        doc = None
        try:
            doc = body()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check(False, "%s ran to the end" % name)
        if doc is not None:
            close_tool(doc)
        wait_idle(60.0)

    def status_text(dock):
        from PySide6 import QtWidgets
        try:
            label = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus") if dock is not None else None
            return label.text() if label is not None else ""
        except RuntimeError:
            return ""

    # ------------------------------------------------------------------------------------------- BUG-4133 / 3759
    def fillet_try(doc, shell, radius, then_esc_after=None, wait_s=60.0):
        Gui.Selection.clearSelection()
        RC.pump(300)
        pick = RC.view_pick(doc, shell, "Edge8")
        with AV.OpLog() as log:
            Gui.runCommand("FoamCAD_Fillet")
            dock = AV._dock("", 6000)
            if dock is None:
                return {"pick": pick, "panel": False}
            field = RC.field(dock, "radius", "Radius")
            AV._type_into(doc, field, radius)
            AV._enter(doc)
            entered = time.time()
            esc_at = None
            if then_esc_after is not None:
                RC.pump(int(then_esc_after * 1000))
                esc_at = time.time()
                AV._esc(doc)
            RC.wait_for(lambda: bool(log.executed("CAD.FILLET")) or (esc_at is not None and jobs_idle()),
                        int(wait_s * 1000), 100)
            took = time.time() - entered
            RC.pump(600)
            text = status_text(AV._dock(ms=200))
            out = {"pick": pick["selection"], "panel": True, "took_s": round(took, 1),
                   "done": [(d["op"], d["status"], d["params"].get("radius"), d["line"][:260]) for d in log.done],
                   "status": text[:300], "jobs": AV._jobs_now(), "idle": jobs_idle(),
                   "esc_to_idle_s": None}
            if esc_at is not None:
                RC.wait_for(jobs_idle, 20000, 100)
                out["esc_to_idle_s"] = round(time.time() - esc_at, 1)
                out["idle"] = jobs_idle()
            return out

    def fillet_rows():
        doc = open_copy(SMALL)
        shell = doc.getObject("ShellSmall")
        v0, undo0, names0 = RC.volume(shell), RC.undo_count(doc), {o.Name for o in doc.Objects}
        from foamcad.sched import scheduler as S
        limit = S.BLEND_LIMIT_BASE_S + S.BLEND_LIMIT_PER_FACE_S * len(shell.Shape.Faces)
        first = fillet_try(doc, shell, "0.05", wait_s=limit + 60.0)
        say("fillet 0.05 Enter:", first)
        lines = " ".join(d[3] for d in first.get("done", ())) + " " + first.get("status", "")
        refused = bool(first.get("done")) and first["done"][-1][1] != "COMMITTED"
        check(first.get("panel") and refused and first["took_s"] <= limit + 15.0,
              "BUG-4133: Fillet r0.05 on ShellSmall Edge8 (view pick, Enter) is refused within its %.0f s run limit"
              % limit, "took %s s; %s" % (first.get("took_s"), first.get("done")))
        check("did not finish within" in lines and RC.is_plain(lines),
              "BUG-4133: the refusal says in plain words that the fillet did not finish and nothing changed",
              lines[:300])
        new = [o.Label for o in doc.Objects if o.Name not in names0]
        check(abs(RC.volume(shell) - v0) < 1e-6 and RC.undo_count(doc) == undo0 and not new and first.get("idle"),
              "BUG-4133: nothing changed after the refusal (no new object, no undo step, no job left)",
              "undo %d->%d; new %s; jobs %s" % (undo0, RC.undo_count(doc), new, first.get("jobs")))
        check(bool(first.get("done")) and "0.05" in str(first["done"][-1][2]),
              "BUG-3759: Enter sends the typed radius 0.05 (no stale radius)", str(first.get("done")))
        close_tool(doc)
        second = fillet_try(doc, shell, "0.05", then_esc_after=2.0, wait_s=30.0)
        say("fillet 0.05 Enter then Esc:", second)
        check(second.get("idle") and second.get("esc_to_idle_s") is not None and second["esc_to_idle_s"] <= 5.0
              and RC.undo_count(doc) == undo0 and abs(RC.volume(shell) - v0) < 1e-6,
              "BUG-4133: Esc 2 s after Enter stops the running fillet job within 5 s, nothing changed",
              "Esc to idle %s s; jobs %s; done %s" % (second.get("esc_to_idle_s"), second.get("jobs"),
                                                      second.get("done")))
        close_tool(doc)
        third = fillet_try(doc, shell, "0.1", wait_s=60.0)
        say("fillet 0.1 Enter:", third)
        fillets = [o for o in doc.Objects if o.Name not in names0 and getattr(o, "Shape", None) is not None
                   and o.Shape.Solids]
        dv = (RC.volume(fillets[-1]) - v0) if fillets else None
        check(bool(third.get("done")) and third["done"][-1][1] == "COMMITTED" and RC.undo_count(doc) == undo0 + 1
              and dv is not None and -1.3 < dv < -1.1,
              "BUG-4133 control: Fillet r0.1 on the same edge still commits one undo step (dV about -1.19 mm3)",
              "done %s; undo %d->%d; dV %s" % (third.get("done"), undo0, RC.undo_count(doc),
                                              None if dv is None else round(dv, 4)))
        return doc

    # ------------------------------------------------------------------------------------------- BUG-3879
    def upto_row():
        doc = open_copy(BODIES)
        body = next(o for o in doc.Objects if o.Label == "K07_fused_r90")
        undo0, v0 = RC.undo_count(doc), RC.volume(body)
        names0 = {o.Name for o in doc.Objects}
        Gui.Selection.clearSelection()
        with AV.OpLog() as log:
            RC.view_pick(doc, body, "Face3")
            RC.keys(doc, {"keys": ["P"], "target": "view"})
            dock = AV._dock("", 6000)
            if dock is None:
                check(False, "BUG-3879: P on Face3 opens the Pull panel")
                return doc
            picked = RC.pointer(doc, {"action": "click", "widget": "FoamCADOptions", "item": "Pick"})
            RC.pump(400)
            target = RC.view_pick(doc, body, "Face8")
            RC.pump(800)
            fields = AV._fields_now(AV._dock(ms=1000) or dock)
            say("up-to after the Face8 pick:", fields, "pick", picked.get("pressed"), target["selection"],
                "focus", AV._focus_name(), "status", status_text(dock)[:200])
            wait_idle(60.0)
            RC.pump(500)
            say("up-to before Enter: status", status_text(AV._dock(ms=300))[:300], "focus", AV._focus_name())
            n0 = len(log.done)
            entered = time.time()
            RC.keys(doc, {"keys": ["Return"], "target": "view"})
            RC.wait_for(lambda: len(log.done) > n0, 30000, 100)
            took = time.time() - entered
            RC.pump(800)
            wait_idle(60.0)
            done = log.done[n0:]
            text = status_text(AV._dock(ms=200))
        say("up-to after Enter:", done, "status", text[:300], "calls", log.calls[-4:])
        new = [o for o in doc.Objects if o.Name not in names0]
        top = None
        for obj in RC.visible_solids(doc):
            top = max(top or -1e9, obj.Shape.BoundBox.ZMax)
        solid = RC.visible_solids(doc)
        vol = RC.volume(solid[-1]) if solid else None
        check("K07_fused_r90.Face8" in str(fields.get("up_to", fields)),
              "BUG-3879: the Up to field takes Face8 from the view pick", str(fields))
        check(bool(done) and done[-1]["op"] == "DIRECT.PULL.UP_TO" and done[-1]["status"] == "COMMITTED"
              and took < 30.0 and RC.undo_count(doc) == undo0 + 1,
              "BUG-3879: Enter in the view commits the up-to Pull Face3 -> Face8 as one undo step",
              "took %.1f s; done %s; undo %d->%d" % (took, [(d["op"], d["status"], d["line"][:160]) for d in done],
                                                     undo0, RC.undo_count(doc)))
        check(not any("inside/outside" in d["line"] for d in done) and vol is not None and vol > v0 + 1.0,
              "BUG-3879: no inside/outside refusal; the body grows (Face3 raised to Face8's height)",
              "volume %.3f -> %s; new %s" % (v0, None if vol is None else round(vol, 3), [o.Label for o in new]))
        return doc

    def upto_refused_row():
        """BUG-3879, Enter half: an up-to whose preview the tool refuses still answers Enter in the view at once,
        in plain words, with nothing changed (base: Enter did nothing)."""
        doc = open_copy(BODIES)
        body = next(o for o in doc.Objects if o.Label == "K07_fused_r90")
        undo0, v0 = RC.undo_count(doc), RC.volume(body)
        Gui.Selection.clearSelection()
        with AV.OpLog() as log:
            RC.view_pick(doc, body, "Face8")
            RC.keys(doc, {"keys": ["P"], "target": "view"})
            dock = AV._dock("", 6000)
            if dock is None:
                check(False, "BUG-3879: P on Face8 opens the Pull panel")
                return doc
            RC.pointer(doc, {"action": "click", "widget": "FoamCADOptions", "item": "Pick"})
            RC.pump(400)
            RC.view_pick(doc, body, "Face8")  # a face up to itself: nothing to pull
            RC.pump(800)
            wait_idle(60.0)
            RC.pump(500)
            say("refused up-to before Enter: status", status_text(AV._dock(ms=300))[:300],
                "fields", AV._fields_now(AV._dock(ms=300) or dock))
            n0 = len(log.done)
            entered = time.time()
            RC.keys(doc, {"keys": ["Return"], "target": "view"})
            RC.wait_for(lambda: len(log.done) > n0, 3000, 100)
            took = time.time() - entered
            RC.pump(600)
            done = log.done[n0:]
            text = status_text(AV._dock(ms=200))
        say("refused up-to after Enter:", done, "status", text[:300])
        line = " ".join(d["line"] for d in done) + " " + text
        # a refused preview is never sent: Enter answers with the refusal on the panel (apply_values' commit gate)
        check(not any(d["status"] == "COMMITTED" for d in done) and "not applied" in text.lower() and RC.is_plain(line)
              and RC.undo_count(doc) == undo0 and abs(RC.volume(body) - v0) < 1e-6,
              "BUG-3879: Enter in the view on a refused up-to answers in plain words, nothing changed",
              "took %.1f s; done %s; status %r" % (took, [(d["op"], d["status"], d["line"][:160]) for d in done],
                                                   text[:160]))
        return doc

    # ------------------------------------------------------------------------------------------- BUG-4136
    def pattern_row():
        doc = open_copy(BODIES)
        k01 = next(o for o in doc.Objects if o.Label == "K01_box")
        k02 = next(o for o in doc.Objects if o.Label == "K02_cyl")
        Gui.Selection.clearSelection()
        undo0, names0 = RC.undo_count(doc), {o.Name for o in doc.Objects}
        Gui.runCommand("FoamCAD_PatternLinear")
        RC.pump(500)
        RC.view_pick(doc, k01, "Face6")
        RC.pump(600)
        RC.view_pick(doc, k02, "Face3", modifiers=["ctrl"])
        RC.pump(800)
        steps = []
        with AV.OpLog() as log:
            dock = AV._dock(ms=300)
            steps.append("Enter to the view (panel open %s, title %r)" % (
                dock is not None, getattr(dock, "_foamcad_title", "") if dock is not None else ""))
            RC.keys(doc, {"keys": ["Return"], "target": "view"})
            RC.wait_for(lambda: bool(log.executed("CAD.BATCH")), 3000, 100)
            dock = AV._dock(ms=3000)
            steps.append("then panel %s, status %r, focus %s" % (dock is not None, status_text(dock)[:160],
                                                                AV._focus_name()))
            entered = None
            if not log.executed("CAD.BATCH") and dock is not None:
                entered = time.time()
                steps.append("Enter to the focus %s" % AV._focus_name())
                RC.keys(doc, {"keys": ["Return"]})
                RC.wait_for(lambda: bool(log.executed("CAD.BATCH")), 30000, 100)
            took = (time.time() - entered) if entered else 0.0
            RC.pump(800)
            wait_idle(60.0)
            done = log.executed("CAD.BATCH")
            single = log.executed("CAD.PATTERN")
            steps.append("status after %r" % status_text(AV._dock(ms=200))[:200])
        say("pattern:", steps, done, single)
        new = [o.Label for o in doc.Objects if o.Name not in names0]
        check(bool(done) and done[-1]["status"] == "COMMITTED" and took < 30.0
              and RC.undo_count(doc) == undo0 + 1 and RC.is_plain(done[-1]["line"]) and bool(new),
              "BUG-4136/BUG-4243/BUG-4304: the K01 + K02 face picks commit the many-body Pattern on Enter (no Done), "
              "one CAD.BATCH, one undo step, in plain words",
              "%s; took %.1f s; done %s; single %s; undo %d->%d; new %s" % (
                  steps, took, [(d["op"], d["status"], d["line"][:160]) for d in done],
                  [(d["op"], d["status"]) for d in single], undo0, RC.undo_count(doc), new))
        return doc

    section("Fillet", fillet_rows)
    section("UpTo", upto_row)
    section("UpToRefused", upto_refused_row)
    section("Pattern", pattern_row)
    for name in opened:
        try:
            FoamApp.closeDocument(name)
        except Exception:  # noqa: BLE001
            pass
    print("P27_AX_ROWS: %d PASS, %d FAIL" % (PASS, FAIL))
    sys.stdout.flush()


main()
