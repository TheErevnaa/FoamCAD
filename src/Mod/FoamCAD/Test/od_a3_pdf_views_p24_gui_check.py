# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W6 lane OD-A3 (live): BUG-3292, Print to PDF on a window that is not a 3D view, driven through the MCP
input tools only (``p24_live``).

With a drawing page in front, the ribbon's Print to PDF opens FoamCAD's form, never the stock file dialog: Esc writes
nothing, a missing folder is refused with the reason while the form stays open, one Done writes the page as a PDF
(TechDraw's own PDF export) and adds no undo step. The same form writes a spreadsheet in front. A stock file dialog
that opens anyway (the base) is recorded and rejected by a watcher, so the run fails instead of hanging.
Run: python <gui_slot.py> p24-od-a3 --runtime j --script Test/od_a3_pdf_views_p24_gui_check.py --json <out.json>
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from p24_live import on_gui  # noqa: E402
import FoamApp as App  # noqa: E402

DIALOGS = []  # stock file dialogs the watcher saw (and rejected)


def wait_for(test, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.3)
    return False


def install_watcher():
    """A GUI-thread timer that rejects any modal file dialog (it runs inside the dialog's own event loop)."""
    def make():
        import FoamGui
        from PySide6 import QtCore, QtWidgets

        def watch():
            modal = QtWidgets.QApplication.activeModalWidget()
            if isinstance(modal, QtWidgets.QFileDialog) and modal.isVisible():
                DIALOGS.append(modal.windowTitle())
                modal.reject()
        timer = QtCore.QTimer(FoamGui.getMainWindow())
        timer.timeout.connect(watch)
        timer.start(250)
        return timer
    return on_gui(make)


def fx_page(doc):
    import Part
    block = doc.addObject("Part::Feature", "Block")
    block.Shape = Part.makeBox(40, 30, 20)
    page = doc.addObject("TechDraw::DrawPage", "Page")
    template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    template.Template = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates", "ISO",
                                     "A4_Landscape_blank.svg")
    page.Template = template
    view = doc.addObject("TechDraw::DrawViewPart", "View")
    page.addView(view)
    view.Source = [block]
    doc.recompute()


def fx_sheet(doc):
    sheet = doc.addObject("Spreadsheet::Sheet", "Sheet")
    sheet.set("A1", "Length")
    sheet.set("B1", "40")
    sheet.set("A2", "Width")
    sheet.set("B2", "30")
    doc.recompute()


class Run:
    def __init__(self, live, lane):
        self.live, self.lane, self.c = live, lane, live.c
        self.doc, self.n = None, 0

    def fresh(self, tag, fixture, show):
        self.close_doc()
        self.n += 1
        made, err = self.c.tool("document_create", name="ODA3%s%d" % (tag, self.n), pid=os.getpid())
        if err:
            raise RuntimeError("document_create: %s" % made)
        self.doc = made["document"]
        self.c.tool("session_attach", session_id=made["session_id"])

        def build():
            import FoamGui
            App.setActiveDocument(self.doc)
            FoamGui.setActiveDocument(self.doc)
            doc = App.getDocument(self.doc)
            fixture(doc)
            doc.getObject(show).ViewObject.doubleClicked()  # opens the page / sheet window in front
        on_gui(build)
        time.sleep(2.0)

    def close_doc(self):
        if self.doc:
            name = self.doc
            self.c.tool("session_detach")
            on_gui(lambda: App.closeDocument(name) if name in App.listDocuments() else None)
            self.doc = None

    def undo(self):
        return on_gui(lambda: App.getDocument(self.doc).UndoCount)

    def front(self):
        """What the window in front is: "page" (a drawing page), "sheet" (a spreadsheet), else its view's type."""
        def read():
            import FoamGui
            view = FoamGui.activeView()
            if view is None:
                return None
            return "page" if hasattr(view, "getPage") else "sheet" if hasattr(view, "getSheet") else str(view)
        return on_gui(read)

    def form_open(self):
        return self.live.active().get("options_tool") == "Print to PDF"

    def status(self):
        def read():
            from Gui.options_host import _find
            dock = _find()
            return dock._foamcad_status.text() if dock is not None and hasattr(dock, "_foamcad_status") else None
        return on_gui(read)

    def open_form(self):
        self.live.esc_to_idle()
        seen = len(DIALOGS)
        self.live.open_tool("Std_PrintPdf", wait_ms=2500)
        opened = wait_for(self.form_open, 10)
        return opened and len(DIALOGS) == seen

    def write(self, label, out, folder, want_bytes=1000):
        _typed, err = self.live.set_field("output", out, then=None)
        keep = self.live.keep_open()
        self.live.commit("Done", wait_ms=4000)
        wrote = wait_for(lambda: os.path.isfile(out) and os.path.getsize(out) > want_bytes, 30)
        time.sleep(0.5)
        data = open(out, "rb").read() if os.path.isfile(out) else b""
        self.lane.check(not err and wrote and data.startswith(b"%PDF") and os.listdir(folder) == [os.path.basename(out)],
                        "%s: one Done writes the PDF" % label, "%s, %d bytes, %s" % (out, len(data), os.listdir(folder)))
        self.lane.note("%s: status after Done: %s" % (label, self.status()))
        if keep:
            self.live.keys("Escape", wait_ms=700)
        self.lane.check(wait_for(lambda: not self.form_open(), 10), "%s: the PDF form closes" % label,
                        self.live.active().get("options_tool"))
        return data

    def page(self):
        self.live.esc_to_idle()
        self.fresh("Page", fx_page, "Page")
        front = self.front()
        self.lane.check(front == "page", "the drawing page is the window in front", front)
        folder = tempfile.mkdtemp(prefix="foamcad_oda3_pdf_")
        out = os.path.join(folder, "page.pdf")
        u0 = self.undo()
        opened = self.open_form()
        self.lane.check(opened, "BUG-3292: on a drawing page the ribbon's Print to PDF opens FoamCAD's form, no file "
                                "dialog", (self.live.active().get("options_tool"), DIALOGS))
        if not opened:
            return
        self.live.shot("page-pdf-form")
        self.live.keys("Escape", wait_ms=700)
        self.lane.check(wait_for(lambda: not self.form_open(), 5) and not os.listdir(folder) and self.undo() == u0,
                        "Esc closes the PDF form, writes nothing, adds no undo step", os.listdir(folder))
        self.lane.check(self.open_form(), "the PDF form opens again on the page")
        bad = os.path.join(folder, "missing", "page.pdf")
        _typed, err = self.live.set_field("output", bad, then=None)
        self.live.commit("Done", wait_ms=2500)
        time.sleep(1.0)
        said = str(self.status())
        self.lane.check(not err and self.form_open() and "does not exist" in said and not os.listdir(folder),
                        "a PDF in a missing folder is refused with the reason, the form stays open", said)
        data = self.write("drawing page", out, folder)
        self.lane.check(b"/Type /Page" in data or b"/Type/Page" in data, "the PDF has a page",
                        "%d bytes" % len(data))
        self.lane.check(self.undo() == u0, "writing the page PDF adds no undo step", "%s -> %s" % (u0, self.undo()))
        self.lane.check(not DIALOGS, "no stock file dialog opened", DIALOGS)

    def sheet(self):
        self.live.esc_to_idle()
        self.fresh("Sheet", fx_sheet, "Sheet")
        front = self.front()
        self.lane.check(front == "sheet", "the spreadsheet is the window in front", front)
        folder = tempfile.mkdtemp(prefix="foamcad_oda3_pdf_")
        out = os.path.join(folder, "sheet.pdf")
        u0 = self.undo()
        opened = self.open_form()
        self.lane.check(opened, "BUG-3292: on a spreadsheet the ribbon's Print to PDF opens FoamCAD's form",
                        (self.live.active().get("options_tool"), DIALOGS))
        if not opened:
            return
        self.write("spreadsheet", out, folder, want_bytes=500)
        self.lane.check(self.undo() == u0, "writing the spreadsheet PDF adds no undo step",
                        "%s -> %s" % (u0, self.undo()))


def scenario(live, lane):
    timer = install_watcher()
    run = Run(live, lane)
    try:
        for step in (run.page, run.sheet):
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - one case failing must not hide the others
                import traceback
                traceback.print_exc()
                lane.check(False, "a case ran to its end", "%s: %s" % (type(exc).__name__, exc))
    finally:
        lane.note("stock file dialogs seen: %s" % DIALOGS)
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        on_gui(timer.stop)


L.run(scenario, "od_a3_pdf_views", timeout=500)
