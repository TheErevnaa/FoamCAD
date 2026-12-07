# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 OD-A, BUG-3212, live: the ribbon's Print can be answered by an agent.

Owner decision 2026-11-20. Std_Print opened the system print dialog, which the MCP input tools cannot answer. The
ribbon's Print on a 3D view now opens a FoamCAD form (stock combo of the installed printers, a path field): Done
prints the view on the chosen printer, and with a file name the printer's own driver writes that file. Ctrl+P keeps
the system print dialog (Test/print_dialog_gui_check.py).

Checked with "Microsoft Print to PDF" and a temporary file only (no real printer job; Done is never pressed with any
other printer): Esc prints nothing; a file in a missing folder is refused with the reason while the form stays open;
Done writes a PDF made by the Microsoft driver (not Qt's own PDF writer) and adds no undo step. BUG-3271: the
drawing printer path opens the same form (when the drawing_panels_ext patch is in the tree).
Driven through the MCP input tools only (``p24_live``).
Run: Distribution/gui_slot.py --script Test/bug3212_print_form_p24_gui_check.py
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

PRINTER = "Microsoft Print to PDF"


def wait_for(test, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.3)
    return False


def form_open(live):
    return live.active().get("options_tool") == "Print"


def form_status(live):
    """The options form's status line (read only)."""
    def read(_doc):
        from Gui.options_host import _find
        dock = _find()
        return dock._foamcad_status.text() if dock is not None and hasattr(dock, "_foamcad_status") else None
    return live.gui(read)


def choose(live, key, text):
    """Pick *text* in the choice field *key*: click the combo, then the item in its list (input tools only)."""
    name, f = live.scroll_to(key)
    if f is None:
        return False
    if str(f.get("value")) == text:
        return True
    point = live.inside(f, live.geometry(name).get("width") or 270, dx=40)
    for _ in range(3):  # a list that did not open, or a click that did not take, is tried again
        live.ptr(action="click", widget=name, point=point, wait_ms=800)
        live.ptr(action="click", item=text, wait_ms=900)
        if str((live.field(key) or {}).get("value")) == text:
            return True
    return False


def close_system_dialogs():
    """Cleanup only: reject a system print dialog the stock Std_Print left open (the fail-first run)."""
    from PySide6 import QtPrintSupport
    shown = [w for w in _qt_live.top_level_widgets()
             if isinstance(w, QtPrintSupport.QPrintDialog) and w.isVisible()]
    for dialog in shown:
        dialog.reject()
    return [d.objectName() for d in shown]


def undo_count(live):
    return live.gui(lambda doc: doc.UndoCount)


def open_print(live):
    live.esc_to_idle()
    live.open_tool("Std_Print", wait_ms=2500)
    return wait_for(lambda: form_open(live), 10)


def drawing_case(live, lane, folder):
    """BUG-3271: the drawing printer path (DRAWING.PRINT send_to_printer) opens the same form; answered here."""
    import inspect
    from Gui import drawing_panels_ext as panels
    if "print_form" not in inspect.getsource(panels.print_sheet_on_printer):
        lane.note("drawing printer path: not moved to the print form in this tree (patch request pending)")
        return
    out = os.path.join(folder, "sheet.pdf")
    content = {"title": "Sheet", "paper_mm": (297.0, 210.0), "factor": 1.0, "offset_mm": (0.0, 0.0),
               "lines": [([(10, 10), (280, 200)], "solid")], "texts": [(20, 20, "FoamCAD", 5.0)]}
    done = []
    opened = L.on_gui(lambda: panels.print_sheet_on_printer(content, None, on_done=lambda ok, why="": done.append(
        (ok, why))))
    lane.check(opened and wait_for(lambda: form_open(live), 8),
               "BUG-3271: the drawing printer path opens the print form, not the system dialog",
               live.active().get("options_tool"))
    if not form_open(live):
        return
    picked = choose(live, "printer", PRINTER)
    typed, err = live.set_field("output", out, then=None)
    if not lane.check(picked and not err and (live.field("printer") or {}).get("value") == PRINTER,
                      "the sheet form holds the test printer and the file", live.field("printer")):
        live.esc_to_idle()
        return
    live.commit("Done", wait_ms=4000)
    wrote = wait_for(lambda: os.path.isfile(out) and os.path.getsize(out) > 500, 60)
    time.sleep(1.0)
    data = open(out, "rb").read() if os.path.isfile(out) else b""
    lane.check(wrote and data.startswith(b"%PDF") and b"Microsoft" in data and done == [(True, "")],
               "BUG-3271: Done prints the sheet through the Microsoft driver and reports it",
               "%d bytes, on_done %s" % (len(data), done))
    live.esc_to_idle()


def scenario(live, lane):
    from PySide6 import QtPrintSupport
    printers = L.on_gui(lambda: list(QtPrintSupport.QPrinterInfo.availablePrinterNames()))
    if not lane.check(PRINTER in printers, "the test printer is installed", printers):
        return
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="PBox", length=live.mm(20), width=live.mm(30),
            height=live.mm(10))
    folder = tempfile.mkdtemp(prefix="foamcad_print_")
    out = os.path.join(folder, "view.pdf")
    u0 = undo_count(live)
    # --- the form opens from the ribbon; Esc prints nothing
    if not lane.check(open_print(live), "BUG-3212: the ribbon's Print opens the FoamCAD print form",
                      live.active().get("options_tool")):
        lane.note("system print dialogs left open, closed by the check: %s" % L.on_gui(close_system_dialogs))
        return
    live.shot("print-form")
    field = live.field("printer") or {}
    lane.check(bool(field) and live.field("output") is not None and not live.active().get("task_dialog"),
               "BUG-3212: the form has the Printer list and the Print to file field", str(field)[:300])
    live.keys("Escape", wait_ms=700)
    lane.check(wait_for(lambda: not form_open(live), 5) and not os.listdir(folder) and undo_count(live) == u0,
               "Esc closes the form, prints nothing, adds no undo step", os.listdir(folder))
    # --- a file in a missing folder is refused with the reason; the form stays open
    lane.check(open_print(live), "BUG-3212: the form opens again")
    lane.check(choose(live, "printer", PRINTER), "BUG-3212: %s is picked in the Printer list" % PRINTER,
               (live.field("printer") or {}).get("value"))
    bad = os.path.join(folder, "missing", "view.pdf")
    typed, err = live.set_field("output", bad, then=None)
    lane.check(not err, "the bad file name is typed", typed)
    live.commit("Done", wait_ms=2500)
    time.sleep(1.0)
    said = str(form_status(live))
    lane.check(form_open(live) and "does not exist" in said and not os.listdir(folder),
               "BUG-3212: a file in a missing folder is refused with the reason, the form stays open", said)
    # --- Done: the Microsoft driver writes the PDF. Never Done on another printer (the default one is real).
    typed, err = live.set_field("output", out, then=None)
    lane.check(not err, "the file name is typed", typed)
    if not lane.check((live.field("printer") or {}).get("value") == PRINTER and not err,
                      "the form holds the test printer and the file before Done", live.field("printer")):
        live.esc_to_idle()
        return
    keep = live.keep_open()
    live.commit("Done", wait_ms=4000)
    wrote = wait_for(lambda: os.path.isfile(out) and os.path.getsize(out) > 1000, 60)
    time.sleep(1.0)  # the spooler may still be closing the file
    data = open(out, "rb").read() if os.path.isfile(out) else b""
    lane.check(wrote and data.startswith(b"%PDF"), "BUG-3212: Done printed the view to the PDF file",
               "%s, %d bytes" % (out, len(data)))
    lane.check(b"Microsoft" in data and b"Qt " not in data,
               "BUG-3212: the file was written by the Microsoft Print to PDF driver, not Qt's PDF writer",
               [m for m in (b"Microsoft", b"Qt ") if m in data])
    lane.note("status after Done: %s" % form_status(live))
    if keep:  # D9 / C14: with "Keep tool open" ticked the form stays for the next print; Esc closes it
        lane.check(form_open(live), "Done keeps the form open (Keep tool open ticked)")
        live.keys("Escape", wait_ms=700)
    lane.check(wait_for(lambda: not form_open(live), 10), "the form closes (Done, or Esc after a kept Done)",
               live.active().get("options_tool"))
    lane.check(undo_count(live) == u0, "printing adds no undo step", "%s -> %s" % (u0, undo_count(live)))
    live.esc_to_idle()
    drawing_case(live, lane, folder)
    for name in os.listdir(folder):
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass


L.run(scenario, "bug3212_print_form", timeout=400)
