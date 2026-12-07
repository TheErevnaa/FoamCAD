# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane B run 15 (live GUI): the empty-view status (BUG-4430) and Export PDF straight after Make Drawing
(BUG-4262 (b)).

BUG-4430: a drawing view whose hidden-line projection finished with no visible edges is reported, and the report
names the cause. A source must have edges to be drawn at all (``_model_objects`` refuses an empty Part feature, a
point-only sketch or a sketch-only Body before any view is made), so the reachable empty case is a source whose
every edge is a straight line along the view direction: a sketch on the Front (XZ) plane holding one vertical line,
seen from Top. Two GUI routes report it:

* A1 a plain document: Base View runs on a pool worker, which draws inline and refuses the view at once;
* A3 a document that links another file: Base View runs in this process, TechDraw draws on its own thread, the view
  commits and the status line reports it when the drawing finishes (``drawing_ready.watch_pending``).

BUG-4262 (b): R24's A1_alt fixture drew too fast to show that Export PDF waits for views still drawing. Here a
310 mm plate with 900 holes (906 faces, isometric hidden-line removal several seconds) is drawn with Make
Drawing; Export PDF is pressed as soon as the sheet appears. A 20 ms sampler records whether any view of the
document is still drawing; the export's receipt gives its submit and finish times. The PDF's vector path count is
compared with a blank sheet and with a reference export made once everything has settled.

Run 16: B4 (BUG-4431) no view draws again after the export has finished; B5 (BUG-4432) the sampler's longest gap
(the GUI thread held) stays under the 5 s hang beat, and under 2 s while the export runs; the export's parts are
timed (TechDraw's render, the PDF read-backs). BUG-4435: ``base_view`` waits on ready states, not on a pause.

Run with ``Distribution/gui_evidence.py --script Test/p27s11b_r15_drawing_gui_check.py``.
"""
from job_wait import resolve as _settled  # noqa: E402
import re
import sys
import time
import traceback
import zlib
from pathlib import Path


def pdf_path_ops(path):
    """Line-to and curve-to operators in the PDF's content streams (Flate or plain)."""
    data = Path(path).read_bytes()
    total = 0
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        raw = match.group(1)
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            pass
        total += len(re.findall(rb"\s[lc]\s", raw))
    return total


def main():
    import FoamApp
    import Part

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from w4_n923_common import EVIDENCE, Kit, Recorder
    from Gui import job_host
    from Gui.commands import invoke
    from Gui.drawing_ready import views_busy
    from foamcad.drawing import handlers as HD
    from foamcad.facade import Quantity

    rec = Recorder("r15draw")
    g = Kit()
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    out = EVIDENCE / "r15"
    out.mkdir(parents=True, exist_ok=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, getattr(result, "message", "no result")))
        return result

    def notice():
        from Gui import statusbar
        return statusbar._LAST_NOTICE[0] or ""

    def option_dock():
        return g.window.findChild(g.QtWidgets.QDockWidget, "FoamCADOptions")

    def field(name):
        return option_dock()._foamcad_fields[name][0]

    def status():
        label = g.window.findChild(g.QtWidgets.QLabel, "FoamCADOptionsStatus")
        return label.text() if label is not None else ""

    def done(settle=True):
        g.click(option_dock()._foamcad_apply_button, 300)
        if settle:
            g.settle()

    def open_panel(command):
        how = g.press_ribbon(command)
        g.pump(300)
        return how if option_dock() is not None and option_dock().isVisible() else None

    def close_panel():
        if option_dock() is not None and option_dock().isVisible():
            option_dock()._foamcad_close()
            g.pump(200)

    def new_doc(name):
        doc = FoamApp.newDocument(name)
        FoamApp.setActiveDocument(doc.Name)
        g.FoamGui.setActiveDocument(doc.Name)
        g.settle()
        return doc

    def views(doc):
        return [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewPart"]

    def new_sheet(name):
        how = open_panel("FoamCAD_DrawingNewSheet")
        if how is not None:
            g.type_into(field("name"), name)
            done()
        return how

    def end_on_sketch(doc, name):
        """SETUP: a sketch on the Front (XZ) plane with one vertical line, 25 mm (global Z)."""
        run("CAD.SKETCH.CREATE", name=name, plane="XZ")
        run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=[mm(0), mm(0)], end=[mm(0), mm(25)])
        g.settle()
        sk = doc.getObject(name)
        return sk, [(round(e.Vertexes[0].Point.z, 6), round(e.Vertexes[-1].Point.z, 6),
                     round(abs(e.Vertexes[-1].Point.x - e.Vertexes[0].Point.x), 9),
                     round(abs(e.Vertexes[-1].Point.y - e.Vertexes[0].Point.y), 9)) for e in sk.Shape.Edges]

    def diagnose(dock):
        """BUG-4435: what a Done click that is not taken met (recorded only when nothing was applied)."""
        app = g.QtWidgets.QApplication
        button = dock._foamcad_apply_button
        try:
            centre = button.mapToGlobal(button.rect().center())
            under = app.widgetAt(centre)
            focus = app.focusWidget()
            return ("form_live=%s retired=%s values=%s can_commit=%s enabled=%s visible=%s under=%s active=%s "
                    "focus=%s popup=%s modal=%s grabber=%s" % (
                        option_dock() is dock, getattr(dock, "_foamcad_retired", False),
                        {k: v for k, v in dock._foamcad_values().items() if k in ("source", "direction", "sheet")},
                        dock._foamcad_can_commit(), button.isEnabled(), button.isVisible(),
                        type(under).__name__ if under is not None else None,
                        type(app.activeWindow()).__name__ if app.activeWindow() is not None else None,
                        "%s(%s)" % (type(focus).__name__, focus.objectName()) if focus is not None else None,
                        app.activePopupWidget() is not None, app.activeModalWidget() is not None,
                        g.QtWidgets.QWidget.mouseGrabber() is not None))
        except Exception as exc:  # noqa: BLE001 - a diagnosis never fails the step
            return "diagnosis failed: %r" % exc

    def base_view(doc, source, direction):
        """Base View panel: Clear the Draw box, pick the source in the tree (selection) with Pick on, View, Done.

        BUG-4435: every step waits on a ready state, not a fixed pause: the panel is a new live form, the pick is in
        the Draw box, the form can commit, and after Done the apply's receipt (a pool worker on a plain document)
        has ended and the view it made, if any, is in the document."""
        before = {o.Name for o in doc.Objects}
        how = open_panel("FoamCAD_DrawingBaseView")
        if how is None:
            return None, "panel did not open", None
        dock = option_dock()

        def button(name):
            return dock.findChild(g.QtWidgets.QToolButton, name)

        clear = button("FoamCADPickClear_source")
        if clear is not None:
            g.click(clear, 200)
            g.wait(lambda: not dock._foamcad_values().get("source"), 10.0)
        g.FoamGui.Selection.clearSelection()
        # Clear may start picking itself (on a later turn): wait for that before deciding to press Pick, then wait
        # for Pick to be on. With Pick off, the selection poll re-targets the form instead (it re-opens on the pick
        # one turn later, retiring this form): the R25 failure clicked Done on the retired form (BUG-4435).
        pick = button("FoamCADPickButton_source")
        if pick is not None and not g.wait(pick.isChecked, 1.0):
            g.click(pick, 200)
        picking = pick is not None and g.wait(pick.isChecked, 10.0)
        g.FoamGui.Selection.addSelection(doc.Name, source)
        g.wait(lambda: source in (option_dock()._foamcad_values().get("source") or ()), 30.0)
        same_form = option_dock() is dock
        dock = option_dock()
        drawn = dock._foamcad_values().get("source")
        # BUG-4435 (run 17): A2 failed on every ERE-3 run (Done taken by nothing: no receipt, status still the pick
        # prompt) and never here, also in an ERE-3-sized window (1296x839) or with a per-key combo search. Letters
        # typed while Pick is on are the machine-dependent input in this flow, so a View that is already shown is
        # not typed (A2's "front" is the default), and Done waits for the form to hold still: the same live form,
        # the pick in the Draw box, the View shown and the gate open on several polls in a row.
        combo = field("direction")
        if str(combo.currentText()).lower() != direction:
            g.pick_combo(combo, direction)

        def steady():
            values = dock._foamcad_values()
            return (option_dock() is dock and source in (values.get("source") or ())
                    and str(values.get("direction")).lower() == direction
                    and dock._foamcad_apply_button.isEnabled() and dock._foamcad_can_commit())

        held = [0]

        def ready_now():
            held[0] = held[0] + 1 if steady() else 0
            g.pump(50)
            return held[0] >= 4

        ready = g.wait(ready_now, 30.0)
        before_click = diagnose(dock)
        notice_before = notice()
        status_before = status()
        g.click(dock._foamcad_apply_button, 100)
        receipt = dock._foamcad_receipt()
        if receipt is None:  # not deferred: the apply ran here, or the click was not taken (what ERE-3 showed)
            g.wait(lambda: dock._foamcad_receipt() is not None or getattr(dock, "_foamcad_retired", False)
                   or status() != status_before, 10.0)
            receipt = dock._foamcad_receipt()
        outcome = None
        if receipt is not None:
            final = _settled(receipt)
            outcome = (getattr(final, "succeeded", None), str(getattr(final, "message", ""))[:160])
        g.settle()
        added = lambda: [o for o in doc.Objects if o.Name not in before and o.TypeId == "TechDraw::DrawViewPart"]  # noqa: E731
        answered = lambda: bool(added()) or "Not applied" in status() or notice() != notice_before  # noqa: E731
        g.wait(answered, 60.0)
        made = added()
        said = status()
        new_notice = notice() if notice() != notice_before else ""
        after_click = "" if made or outcome else " | before Done: %s | after: %s" % (before_click, diagnose(dock))
        close_panel()
        return (made[0] if made else None), "drawn=%s picking=%s same_form=%s ready=%s receipt=%s status=%r notice=%r%s" % (
            drawn, picking, same_form, ready, outcome, said[:240], new_notice[:240], after_click), (said + " | " + new_notice)

    # ================================================================== A: BUG-4430, plain document (pool worker)
    doc = new_doc("R15Plain")
    sk, edges = end_on_sketch(doc, "SkLine")
    rec.step("A0 fixture: one vertical sketch line on the Front plane", "SETUP facade; READ",
             "one edge from z 0 to z 25, no x/y extent", edges == [(0.0, 25.0, 0.0, 0.0)], str(edges))
    rec.step("A0b New Sheet panel", "GUI ribbon + typed name + Done", "sheet Sh",
             new_sheet("Sh") is not None and doc.getObject("Sh") is not None, str([o.Name for o in doc.Objects]))
    view, detail, said = base_view(doc, "SkLine", "top")
    rec.step("A1 Base View of the line seen end-on (Top) is refused and the reason names the direction",
             "GUI ribbon + Draw pick (tree selection) + View combo + Done; READ status/notice",
             "no view; text 'has no visible edges; from this direction every edge ... choose another direction'",
             view is None and "has no visible edges" in said and "from this direction every edge" in said
             and "solids or faces" not in said, detail)
    view, detail, said = base_view(doc, "SkLine", "front")
    drew = view is not None and g.wait(lambda: len(view.getVisibleEdges()) > 0, 30.0)
    rec.step("A2 control: the same sketch from Front draws its line", "GUI panel as A1, View front; READ",
             "one view with visible edges", drew,
             detail + " edges=%s" % (len(view.getVisibleEdges()) if view is not None else None))

    # ================================================================== A3: BUG-4430, document linking another file
    lib = new_doc("R15Lib")
    box = lib.addObject("Part::Feature", "Block")
    box.Shape = Part.makeBox(30, 20, 10)
    lib.recompute()
    lib.saveAs(str(out / "r15_lib.FCStd"))
    doc = new_doc("R15Main")
    doc.saveAs(str(out / "r15_main.FCStd"))  # an external link needs a saved owner document
    link = doc.addObject("App::Link", "BlockLink")
    link.LinkedObject = box
    link.Placement.Base = FoamApp.Vector(60, 0, 0)
    doc.recompute()
    doc.save()
    g.settle()
    dependents = [d.Name for d in doc.getDependentDocuments() if d.Name != doc.Name]
    sk, edges = end_on_sketch(doc, "SkLine")
    sheet_ok = new_sheet("Sh") is not None and doc.getObject("Sh") is not None
    rec.step("A3a fixture: a document linking another file, the same sketch, a sheet",
             "SETUP (App::Link to r15_lib.FCStd) + facade sketch + GUI New Sheet; READ",
             "depends on R15Lib (drawing commands then run in this process)",
             dependents == ["R15Lib"] and edges == [(0.0, 25.0, 0.0, 0.0)] and sheet_ok, "%s %s" % (dependents, edges))
    from Gui import statusbar
    statusbar._LAST_NOTICE[0] = ""
    view, detail, said = base_view(doc, "SkLine", "top")
    reported = g.wait(lambda: "has no visible edges" in notice(), 60.0)
    late = notice()
    rec.step("A3 Base View from Top commits, and when TechDraw has drawn it the status line reports the empty view "
             "with the end-on reason", "GUI panel as A1; READ the status-line notice for up to 60 s",
             "one view; notice 'Drawing view <label> has no visible edges; from this direction every edge ... "
             "(Undo removes the view)'",
             view is not None and reported and "from this direction every edge" in late
             and "(Undo removes the view)" in late and "solids or faces" not in late,
             "%s | late notice=%r | waiting=%s edges=%s" % (
                 detail, late[:260], None if view is None else view.waitingForResult(),
                 None if view is None else len(view.getVisibleEdges())))
    rec.step("A3b the reason comes from the view's own sources and direction", "READ handlers.seen_end_on",
             "True for the Top view of the vertical line", view is not None and HD.seen_end_on(view), "")

    # ================================================================== B: BUG-4262 (b), Export PDF straight after Make Drawing
    doc = new_doc("R15Heavy")
    n = 30
    plate = Part.makeBox(10.0 * n + 10, 10.0 * n + 10, 8)
    holes = [Part.makeCylinder(3, 8, FoamApp.Vector(10 + 10 * i, 10 + 10 * j, 0)) for i in range(n) for j in range(n)]
    part = doc.addObject("Part::Feature", "Plate")
    part.Shape = plate.cut(Part.makeCompound(holes))
    doc.recompute()
    doc.saveAs(str(out / "r15_heavy.FCStd"))
    g.settle()
    rec.step("B0 fixture: perforated plate", "SETUP (Part::Feature)", "one solid, more than 900 faces",
             len(part.Shape.Solids) == 1 and len(part.Shape.Faces) > 900, "faces=%d" % len(part.Shape.Faces))

    samples = []
    t0 = time.monotonic()

    def sample():
        try:
            flags = "".join("1" if v.waitingForResult() else "0" for v in views(doc))
            jobs = ",".join("%s:%s" % (r.command_id.split(".")[-1], r.state) for _e, r, _t in job_host.host().jobs())
            entry = job_host.host().entries.get(doc.Name)
            if entry is not None:
                sched = entry.scheduler
                jobs += " run=%s held=%s recheck=%s" % (
                    [(t.kind, t.command.command_id) for t in sched._running],
                    [bool(sched.pinned_hold(t)) for t in sched._queue if t.kind == "pinned"], sched._hold_recheck)
            samples.append((time.monotonic(), bool(views_busy(doc)), len(views(doc)), flags, jobs))
        except Exception:  # noqa: BLE001 - document closing
            pass
    timer = g.QtCore.QTimer()
    timer.setInterval(20)
    timer.timeout.connect(sample)
    timer.start()

    # BUG-4432: how long each part of the export holds the GUI thread (TechDraw's render, the PDF read-backs)
    import TechDrawGui
    from foamcad.drawing import pdf as PDF
    phases = []

    def timed(owner, name):
        original = getattr(owner, name)

        def wrapper(*args, **kwargs):
            start = time.monotonic()
            try:
                return original(*args, **kwargs)
            finally:
                phases.append((name, round(start - t0, 3), round(time.monotonic() - start, 3)))
        setattr(owner, name, wrapper)
        return owner, name, original
    patched = [timed(TechDrawGui, "exportPageAsPdf"), timed(PDF, "inspect_pdf"), timed(PDF, "visible_texts"),
               timed(PDF, "add_text_layer"), timed(HD, "refresh_document")]

    g.FoamGui.Selection.clearSelection()
    how = open_panel("FoamCAD_DrawingMake")
    made_at = None
    if how is not None:
        done(settle=False)
        g.wait(lambda: doc.getObject("Drawing") is not None and len(views(doc)) >= 4, 300.0)
        made_at = time.monotonic()
    pdf = out / "after_make.pdf"
    if pdf.exists():
        pdf.unlink()
    how_pdf = open_panel("FoamCAD_DrawingExportPdf")
    clicked_at = None
    if how_pdf is not None:
        g.pick_combo(field("sheet"), "Drawing")
        g.type_into(field("path"), str(pdf))
        clicked_at = time.monotonic()
        done(settle=False)
        g.wait(lambda: pdf.exists() and pdf.stat().st_size > 0 and job_host.host().jobs() == [], 300.0)
    g.settle()
    g.wait(lambda: not views_busy(doc), 120.0)
    g.pump(3000)  # BUG-4431: the views must stay idle after the export (they were recomputed by it)
    timer.stop()
    for owner, name, original in patched:
        setattr(owner, name, original)
    entry = job_host.host().entries.get(doc.Name)
    receipts = [r for r in (entry.scheduler.history if entry else []) if r.command_id == "DRAWING.EXPORT.PDF"]
    receipt = receipts[-1] if receipts else None
    sub = receipt.submitted if receipt else None
    fin = receipt.finished if receipt else None
    busy_at_submit = sub is not None and any(s[1] for s in samples if abs(s[0] - sub) <= 0.05)
    # while the export was queued (samples are taken, so the GUI thread was free) a view was still drawing; a pinned
    # export then runs inline in one GUI turn (the sampler is blocked until it ends)
    waiting = [s for s in samples if sub is not None and fin is not None and sub <= s[0] < fin and "PDF:" in s[4]]
    idle = [s[0] for s in waiting if not s[1]]
    # the hold looks again every 0.1 s (Scheduler.hold_poll_s): a sample may see the views settled just before the
    # export starts, never long after
    held_all_along = bool(waiting) and (not idle or all(t - idle[0] <= 0.25 for t, *_ in waiting if t >= idle[0]))
    last_busy = max((s[0] for s in samples if s[1]), default=None)
    ok_receipt = receipt is not None and receipt.result is not None and receipt.result.succeeded
    rel = lambda t: None if t is None else round(t - t0, 3)  # noqa: E731
    timeline = ("make_seen=%s export_clicked=%s submitted=%s finished=%s last_busy=%s busy_samples=%d/%d "
                "samples_while_queued=%d idle_while_queued=%d held=%s" % (
                    rel(made_at), rel(clicked_at), rel(sub), rel(fin), rel(last_busy),
                    sum(1 for s in samples if s[1]), len(samples), len(waiting), len(idle), held_all_along))
    rec.note(timeline)
    (out / "timeline.txt").write_text("\n".join("%.3f %d %d %s %s" % (s[0] - t0, s[1], s[2], s[3], s[4])
                                                for s in samples), encoding="utf-8")
    rec.step("B1 Make Drawing then Export PDF at once: views are still drawing when the export is submitted",
             "GUI ribbon Make Drawing + Done; sheet seen; ribbon Export PDF + sheet combo + typed path + Done; "
             "READ sampler", "views_busy True at the export's submit time", how is not None and how_pdf is not None
             and busy_at_submit, timeline)
    rec.step("B2 the export waited in the queue while the views drew, then succeeded",
             "READ receipt + sampler", "while queued every sample saw a view drawing, except at most 0.25 s after the "
             "last one finished (the hold's 0.1 s poll); more than 2 s from submit to finish; receipt succeeded",
             ok_receipt and held_all_along and fin - sub > 2.0,
             "%s | %s" % (timeline, None if receipt is None else (receipt.outcome, receipt.detail[:120],
                                                                   getattr(receipt.result, "message", "")[:160])))

    # BUG-4431: once the export has finished no view draws again (TechDraw's redrawCommand recomputed them all)
    busy_after = [round(s[0] - t0, 3) for s in samples if fin is not None and s[0] > fin and s[1]]
    rec.step("B4 after the export no view is recomputed", "READ sampler for 3 s after the export finished",
             "no sample with a view drawing after the export's finish", fin is not None and not busy_after
             and samples and samples[-1][0] - fin > 2.5,
             "finished=%s busy_after=%s last_sample=%s" % (rel(fin), busy_after[:5],
                                                           rel(samples[-1][0]) if samples else None))

    # BUG-4432: the GUI thread is never held over the hang beat (5 s), and the export holds it briefly
    stamps = [s[0] for s in samples]
    gaps = sorted(((round(b - a, 3), round(a - t0, 3)) for a, b in zip(stamps, stamps[1:])), reverse=True)
    (out / "gaps.txt").write_text("gaps %s\nphases %s\n" % (gaps[:20], phases), encoding="utf-8")
    rec.note("longest GUI gaps (s, at): %s; export phases (name, at, s): %s" % (gaps[:6], phases))
    # the first export (the one queued behind the drawing views) starts on its own GUI turn: a sample lies between the
    # last view's drawing and the export (they ran back to back as one block before the settle step)
    start = next((t0 + at for name, at, _s in phases if name == "exportPageAsPdf"), None)
    between = [s for s in samples if last_busy is not None and start is not None and last_busy < s[0] < start]
    render = next((s for name, _at, s in phases if name == "exportPageAsPdf"), None)
    rec.step("B5 the GUI thread is never held over the hang beat, and the export runs on its own GUI turn",
             "READ the 20 ms sampler's gaps from Make Drawing to the end; the export's timed parts",
             "every gap < 5.0 s; a sample between the last view's drawing and the export's start",
             bool(gaps) and gaps[0][0] < 5.0 and bool(between),
             "longest=%s samples_between=%d export_render_s=%s" % (gaps[:3], len(between), render))

    # reference exports: the same sheet once settled, and a blank sheet
    ref = out / "settled.pdf"
    blank = out / "blank.pdf"
    for path in (ref, blank):
        if path.exists():
            path.unlink()
    run("DRAWING.EXPORT.PDF", sheet="Drawing", path=str(ref), overwrite=True)
    run("DRAWING.NEW_SHEET", name="Blank")
    run("DRAWING.EXPORT.PDF", sheet="Blank", path=str(blank), overwrite=True)
    counts = {p.name: (pdf_path_ops(p) if p.exists() else None) for p in (pdf, ref, blank)}
    edge_total = sum(len(v.getVisibleEdges()) for v in views(doc))
    rec.step("B3 the PDF written straight after Make Drawing has the views' edges",
             "READ PDF content streams (l/c path operators)",
             "more paths than a blank sheet, and at least 99% of a reference export made after settling",
             None not in counts.values() and counts[pdf.name] > counts[blank.name]
             and counts[pdf.name] >= 0.99 * counts[ref.name], "%s visible_edges=%d" % (counts, edge_total))

    # BUG-4432: Esc cancels an export that waits behind views still drawing (the export's own render, ~2 s on the
    # GUI thread, cannot take a key; it is under the hang beat, B5)
    close_panel()
    part.Placement.Base = FoamApp.Vector(5, 0, 0)
    doc.recompute()
    redrawing = g.wait(lambda: views_busy(doc), 30.0)
    esc_pdf = out / "cancelled.pdf"
    if esc_pdf.exists():
        esc_pdf.unlink()
    esc_receipt = None
    queued_state = None
    if redrawing and open_panel("FoamCAD_DrawingExportPdf") is not None:
        g.pick_combo(field("sheet"), "Drawing")
        g.type_into(field("path"), str(esc_pdf))
        done(settle=False)
        esc_receipt = option_dock()._foamcad_receipt() if option_dock() is not None else None
        queued_state = getattr(esc_receipt, "state", None)
        g.QtTest.QTest.keyClick(field("path"), g.Q.Key_Escape)
        g.pump(300)
    g.wait(lambda: job_host.host().jobs() == [] and not views_busy(doc), 180.0)
    g.pump(500)
    rec.step("B6 Esc cancels an export that is waiting for views still drawing",
             "SETUP move the plate (views draw again); GUI ribbon Export PDF + sheet + typed path + Done; Esc; READ",
             "the export was queued; after Esc its receipt is cancelled, no PDF is written, the panel is closed",
             redrawing and queued_state in ("queued", "running") and esc_receipt is not None
             and getattr(esc_receipt, "outcome", "") == "cancelled" and not esc_pdf.exists()
             and (option_dock() is None or not option_dock().isVisible()),
             "redrawing=%s queued_state=%s final=%s pdf=%s" % (
                 redrawing, queued_state, esc_receipt, esc_pdf.exists()))

    close_panel()
    for name in ("R15Heavy", "R15Main", "R15Lib", "R15Plain"):
        try:
            FoamApp.closeDocument(name)
        except Exception:  # noqa: BLE001
            pass
    g.settle()
    rec.dump()
    return 1 if rec.failed else 0


try:
    sys.exit(main())
except SystemExit:
    raise
except Exception:
    traceback.print_exc()
    print("[FAIL] p27s11b_r15_drawing_gui_check raised %s" % traceback.format_exc().splitlines()[-1], flush=True)
    raise
