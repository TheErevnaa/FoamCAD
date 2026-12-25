# SPDX-License-Identifier: LGPL-2.1-or-later
"""Named views, image capture, turntable and the update check (UX-3, IO-6, UX-8).

A saved view is the exact camera of the active 3D view (perspective or orthographic,
field of view or view height) with its draw style and shown objects, stored on the
document with ``CAD.CAMERA.SET`` (BUG-2855: one undo step through the facade) in the
camera store the Camera panel and ``view_capture`` use (BUG-2779), so it travels with
the file. Capture runs ``View3DInventorPy.saveImage`` with the safe offscreen
renderer; the turntable orbits the camera about the vertical axis through what it
looks at and writes one numbered PNG per step. Neither edits the model, so neither is
a facade operation or an undo step.
"""

from __future__ import annotations

import os

import FoamApp
import FoamGui

try:
    from . import camera_view, capture, named_views
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import camera_view  # type: ignore[no-redef]
    import capture  # type: ignore[no-redef]
    import named_views  # type: ignore[no-redef]
try:
    from .icon_map import icon_path
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from icon_map import icon_path  # type: ignore[no-redef]
try:
    from .input_context import current_tab
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from input_context import current_tab  # type: ignore[no-redef]
try:
    from .statusbar import user_message, user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_message, user_warning  # type: ignore[no-redef]
try:
    from Gui.commands import _FoamCADCommand, invoke
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand, invoke  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

PREF_PATH = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
SAVE_PICTURE_PATH = "User parameter:BaseApp/Preferences/View"


def active_view():
    gui_doc = FoamGui.ActiveDocument
    try:
        view = getattr(gui_doc, "ActiveView", None) if gui_doc is not None else None
        return view if view is not None and hasattr(view, "getCamera") else None
    except ReferenceError:  # BUG-4439: a closed document's (or view's) deleted wrapper has no view
        return None


def view_names(doc) -> list[str]:
    """The named views (every camera in the document's store), case-insensitively sorted."""
    from foamcad.cad import camera_ops  # noqa: PLC0415

    return sorted(camera_ops.load_store(doc), key=str.casefold) if doc is not None else []


def _draw_style(view) -> str:
    """The view's draw style (the viewer's override mode); "" when the viewer cannot say."""
    try:
        return str(view.getViewer().getOverrideMode() or "")
    except (AttributeError, RuntimeError):
        return ""


def _sync_draw_style_action(style: str) -> None:  # pragma: no cover - GUI host
    """Tick Std_DrawStyle's matching entry so the ribbon shows what the viewer now does."""
    try:
        actions = FoamGui.Command.get("Std_DrawStyle").getAction()
        index = named_views.DRAW_STYLES.index(style)
        if index < len(actions):
            actions[index].setChecked(True)
    except (AttributeError, RuntimeError, ValueError):
        pass


def _viewport_size(view) -> tuple[int, int]:
    """The 3D view's size in pixels (at least 1 x 1)."""
    try:
        width, height = view.getSize()
    except (AttributeError, RuntimeError, TypeError, ValueError):
        width, height = 1280, 960
    return max(int(width), 1), max(int(height), 1)


def read_view_state(doc, view) -> dict:
    """What Save View keeps: {"camera": the view's exact camera (stored form), "view": {style, hidden, shown}}."""
    from foamcad.cad import camera_ops  # noqa: PLC0415

    width, height = _viewport_size(view)
    camera = camera_ops.stored_form(camera_view.read_exact(view, width, height))
    state = {"hidden": sorted(o.Name for o in doc.Objects if hasattr(o, "Visibility") and not o.Visibility),
             "shown": sorted(o.Name for o in doc.Objects if hasattr(o, "Visibility") and o.Visibility)}
    style = _draw_style(view)
    if style in named_views.DRAW_STYLES:
        state["style"] = style
    return {"camera": camera, "view": state}


def save_view(name: str, doc=None, view=None, then=None):
    """Save the active camera, draw style and shown objects as *name* (BUG-2855: CAD.CAMERA.SET, one undo step).

    Raises ValueError with advice before anything is stored; returns invoke's result (`then(result)` after)."""
    doc = doc or FoamApp.ActiveDocument
    view = view or active_view()
    if doc is None or view is None:
        raise ValueError(tr("Open a 3D view first."))
    name = named_views.clean_name(name)
    state = read_view_state(doc, view)
    return invoke("CAD.CAMERA.SET", then=then, name=name, **state["camera"], view=state["view"])


def restore_view(name: str, doc=None, view=None) -> None:
    """Apply named view *name*: its exact camera, and the draw style and shown objects it was saved with."""
    from foamcad.cad import camera as exact_camera  # noqa: PLC0415
    from foamcad.cad import camera_ops  # noqa: PLC0415

    doc = doc or FoamApp.ActiveDocument
    view = view or active_view()
    if doc is None or view is None:
        raise ValueError(tr("Open a 3D view first."))
    store = camera_ops.load_store(doc)
    if name not in store:
        raise ValueError(tr("There is no saved view named {name!r}.").format(name=name))
    size = _viewport_size(view)
    camera_view.apply_exact(view, exact_camera.Camera.from_dict(store[name]["camera"]), size[0] / size[1])
    saved = store[name].get("view") or {}
    style = named_views.style_to_apply(saved, _draw_style(view))
    if style is not None:
        view.getViewer().setOverrideMode(style)
        _sync_draw_style_action(style)
    state = {o.Name: o.Visibility for o in doc.Objects if hasattr(o, "Visibility")}
    for obj_name, visible in named_views.visibility_changes(saved, state):
        doc.getObject(obj_name).Visibility = visible


def ensure_safe_save_picture(transparent: bool = False) -> str:
    """BUG-365: make sure the offscreen renderer is one that leaves rubber-band selection intact."""
    group = FoamApp.ParamGet(SAVE_PICTURE_PATH)
    current = group.GetString("SavePicture", "")
    safe = capture.safe_save_picture(current, transparent)
    if safe != current:
        group.SetString("SavePicture", safe)
    return safe


def scene_capture():
    """PLAN-028 A3: the capture that keeps the view's effects (``Gui/scene_fx/capture.py``)."""
    try:
        from .scene_fx import capture as scene  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from scene_fx import capture as scene  # type: ignore[no-redef]  # noqa: PLC0415
    return scene


def save_image(path: str, size, background: str, view=None) -> str:
    """Write the active view to *path*; size None means the window's own size."""
    view = view or active_view()
    if view is None:
        raise ValueError(tr("Open a 3D view first."))
    capture.check_format(path, background)
    background = capture.background_arg(background)
    if size is None:
        widget_size = (1280, 720)
        try:
            widget = view.graphicsView()  # BUG-4920: this view's own, also while no window is active
            widget_size = (widget.width(), widget.height())
        except Exception:  # noqa: BLE001 - fall back to HD
            pass
        size = widget_size
    width, height = capture.validate_size(*size)
    ensure_safe_save_picture(background == "Transparent")
    folder = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(folder):
        raise ValueError(tr("The folder {folder} does not exist.").format(folder=folder))
    scene_capture().grab(view, path, width, height, background)  # PLAN-028: keeps shadows / AO when shown
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise ValueError(tr("The image was not written to {path}; check the folder is writable.").format(path=path))
    return path


def print_params(values, printers):
    """BUG-3212: the Print form -> (printer, output file) (pure).

    An empty file prints on the printer. A file is written by that printer's own driver (Microsoft Print to PDF,
    the XPS writer) without a save prompt of its own."""
    printer = str(values.get("printer") or "").strip()
    if printer not in printers:
        raise ValueError(tr("Pick a printer from the list: {printer!r} is not an installed printer.").format(
            printer=printer))
    output = str(values.get("output") or "").strip()
    if output:
        output = os.path.abspath(output)
        folder = os.path.dirname(output)
        if not os.path.isdir(folder):
            raise ValueError(tr("The folder {folder} does not exist.").format(folder=folder))
    return printer, output


def print_image_size(width: int, height: int, longest: int = capture.MAX_SIDE) -> tuple[int, int]:
    """The view image for a page of width x height device pixels: the page's shape, longest side <= longest (pure)."""
    scale = min(1.0, float(longest) / max(width, height, 1))
    return max(capture.MIN_SIDE, int(width * scale)), max(capture.MIN_SIDE, int(height * scale))


def print_on(printer_name: str, output: str, paint, prepare=None) -> None:  # pragma: no cover - GUI host, a printer
    """BUG-3212 / BUG-3271: print on *printer_name* with no system dialog. ``prepare(printer)`` sets the page (size,
    document name) before ``paint(printer)``, which draws and returns False when the printer would not start. With
    *output*, the printer's own driver writes that file (Microsoft Print to PDF, the XPS writer)."""
    from PySide6 import QtPrintSupport  # noqa: PLC0415

    printer = QtPrintSupport.QPrinter(QtPrintSupport.QPrinter.ScreenResolution)
    printer.setPrinterName(printer_name)
    if printer.printerName() != printer_name:
        raise ValueError(tr("The printer {printer} is not available.").format(printer=printer_name))
    printer.setFullPage(True)
    if prepare is not None:
        prepare(printer)
    if output:
        # setOutputFileName would switch a ".pdf" name to Qt's own PDF writer and bypass the printer; set on the
        # engine, the chosen printer's driver writes the file
        printer.printEngine().setProperty(QtPrintSupport.QPrintEngine.PPK_OutputFileName, output)
    if paint(printer) is False:
        raise ValueError(tr("The printer {printer} could not start.").format(printer=printer_name))


def _paint_view(view, printer) -> bool:  # pragma: no cover - GUI host
    """Draw the 3D view on *printer*'s page, filling it on a white background (as Std_Print does). False when the
    printer would not start."""
    import tempfile  # noqa: PLC0415

    from PySide6 import QtCore, QtGui  # noqa: PLC0415

    width, height = print_image_size(printer.width(), printer.height())
    handle, png = tempfile.mkstemp(suffix=".png", prefix="foamcad_print_")
    os.close(handle)
    try:
        save_image(png, (width, height), "White", view=view)
        image = QtGui.QImage(png)
        painter = QtGui.QPainter()
        if not painter.begin(printer):
            return False
        try:
            painter.drawImage(QtCore.QRect(0, 0, printer.width(), printer.height()), image)
        finally:
            painter.end()
    finally:
        try:
            os.remove(png)
        except OSError:
            pass
    return True


def print_view(view, printer_name: str, output: str = "") -> None:  # pragma: no cover - GUI host, a printer
    """Print the 3D view on *printer_name*, filling the page on a white background (as Std_Print does)."""

    def prepare(printer):
        doc = FoamApp.ActiveDocument
        printer.setDocName(doc.Label if doc is not None else "FoamCAD")

    print_on(printer_name, output, lambda printer: _paint_view(view, printer), prepare)


def pdf_path(values) -> str:
    """BUG-3284: the Print to PDF form -> the PDF file to write (pure). A name not ending in .pdf gets it, as the
    stock save dialog adds it; the folder must exist."""
    output = str(values.get("output") or "").strip()
    if not output:
        raise ValueError(tr("Type the PDF file name, or pick it with the button."))
    output = os.path.abspath(output)
    if os.path.splitext(output)[1].lower() != ".pdf":
        output += ".pdf"  # i18n-ok: a file suffix
    folder = os.path.dirname(output)
    if not os.path.isdir(folder):
        raise ValueError(tr("The folder {folder} does not exist.").format(folder=folder))
    return output


def write_view_pdf(view, output: str) -> None:  # pragma: no cover - GUI host
    """BUG-3284: write the 3D view to the PDF file *output* with Qt's PDF writer, as Std_PrintPdf does (landscape
    page), with no printer and no system dialog."""
    from PySide6 import QtGui, QtPrintSupport  # noqa: PLC0415

    printer = QtPrintSupport.QPrinter(QtPrintSupport.QPrinter.ScreenResolution)
    printer.setOutputFormat(QtPrintSupport.QPrinter.PdfFormat)
    printer.setPageOrientation(QtGui.QPageLayout.Landscape)
    printer.setOutputFileName(output)
    printer.setCreator("FoamCAD")
    doc = FoamApp.ActiveDocument
    printer.setDocName(doc.Label if doc is not None else "FoamCAD")
    if not _paint_view(view, printer):
        raise ValueError(tr("{path} could not be written.").format(path=output))


def print_form(job, what: str, on_done=None):  # pragma: no cover - GUI host
    """BUG-3212 / BUG-3271: FoamCAD's print form, in place of the system print dialog, which on Windows is the
    OS-modal PrintDlgEx that blocks the GUI thread and that the MCP input tools cannot answer. A stock combo of the
    installed printers and a path field; Done calls ``job(printer, output)`` (it prints, or raises ValueError with
    the reason, which the form shows). ``on_done(ok, reason)`` hears each Done. Returns the form, or None when no
    printer is installed."""
    from types import SimpleNamespace  # noqa: PLC0415

    from PySide6 import QtPrintSupport  # noqa: PLC0415
    try:
        from .options_host import OptionField, show_options  # noqa: PLC0415
    except ImportError:
        from options_host import OptionField, show_options  # type: ignore[no-redef]  # noqa: PLC0415

    printers = list(QtPrintSupport.QPrinterInfo.availablePrinterNames())
    if not printers:
        user_warning(tr("[FoamCAD] Print: no printer is installed.\n"))
        if on_done is not None:
            on_done(False, "no printer is installed")
        return None
    default = QtPrintSupport.QPrinterInfo.defaultPrinterName()
    default = default if default in printers else printers[0]

    def apply(values):
        try:
            name, output = print_params(values, printers)
            job(name, output)
        except ValueError as exc:
            if on_done is not None:
                on_done(False, str(exc))
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                   artifacts=())
        said = (tr("Printed {what} on {printer} to {path}").format(what=what, printer=name, path=output) if output
                else tr("Printed {what} on {printer}").format(what=what, printer=name))
        user_message("[FoamCAD] %s\n" % said)
        if on_done is not None:
            on_done(True, "")
        # D-B025-4: the written file is an artifact, so the panel names it instead of "No change"
        return SimpleNamespace(status="COMMITTED", succeeded=True, needs_review=False, message=said,
                               artifacts=tuple(SimpleNamespace(kind="file", path=output, payload={}) for _ in [output]
                                               if output), warnings=())

    fields = (OptionField("printer", "Printer", "choice", default, choices=tuple(printers),
                          help="The printer to print on"),
              OptionField("output", "Print to file", "path", "", path_mode="save",
                          filters="PDF (*.pdf);;XPS (*.xps *.oxps);;All files (*)", folder_key="Print",
                          remember=False,
                          help="Empty prints on the printer. A file name has the printer's driver (Microsoft Print "
                               "to PDF, the XPS writer) write that file"))
    return show_options("Print", "Print", fields, apply,
                        instructions=tr("Done prints {what} (the model does not change). Esc closes.").format(
                            what=what),
                        prompt=tr("Choose the printer or a file name, then Done."))


def pdf_form(job, what: str):  # pragma: no cover - GUI host
    """BUG-3284: FoamCAD's Print to PDF form, in place of Std_PrintPdf's save dialog, which on Windows is the native
    file dialog: a script's selectFile + accept leaves it open and writes nothing, and the MCP input tools cannot
    answer it. One path field; Done calls ``job(path)`` (it writes the file, or raises ValueError with the reason,
    which the form shows)."""
    from types import SimpleNamespace  # noqa: PLC0415

    try:
        from .options_host import OptionField, show_options  # noqa: PLC0415
    except ImportError:
        from options_host import OptionField, show_options  # type: ignore[no-redef]  # noqa: PLC0415

    def apply(values):
        try:
            output = pdf_path(values)
            job(output)
        except ValueError as exc:
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                   artifacts=())
        said = tr("Wrote {what} to {path}").format(what=what, path=output)
        user_message("[FoamCAD] %s\n" % said)
        # D-B025-4: the written file is an artifact, so the panel names it instead of "No change"
        return SimpleNamespace(status="COMMITTED", succeeded=True, needs_review=False, message=said,
                               artifacts=tuple(SimpleNamespace(kind="file", path=output, payload={}) for _ in [output]
                                               if output), warnings=())

    fields = (OptionField("output", "PDF file", "path", "", path_mode="save", filters="PDF (*.pdf)",
                          folder_key="Print", remember=False,
                          help="The PDF file to write; a name without .pdf gets it"),)
    return show_options("Print to PDF", "Print to PDF", fields, apply,
                        instructions=tr("Done writes {what} to the PDF file (the model does not change). Esc "
                                        "closes.").format(what=what),
                        prompt=tr("Choose the PDF file, then Done."))


def pdf_kind(view) -> str:
    """BUG-3292 (pure): which writer the ribbon's Print to PDF uses for the active window's view: "3d" (a 3D view),
    "page" (a drawing page), "sheet" (a spreadsheet), "widget" (any other window: a text editor, a web page), or ""
    when no window is open."""
    if view is None:
        return ""
    if hasattr(view, "getCamera"):
        return "3d"
    if hasattr(view, "getPage"):
        return "page"
    if hasattr(view, "getSheet"):
        return "sheet"
    return "widget"


def cell_index(address: str) -> tuple[int, int]:
    """BUG-3292 (pure): a spreadsheet address ("B12", "AA3") -> 0-based (row, column)."""
    letters = "".join(ch for ch in address if ch.isalpha()).upper()
    digits = "".join(ch for ch in address if ch.isdigit())
    if not letters or not digits:
        raise ValueError(address)
    col = 0
    for ch in letters:
        col = col * 26 + (ord(ch) - ord("A") + 1)
    return int(digits) - 1, col - 1


def _pdf_printer(output: str):  # pragma: no cover - GUI host
    """A landscape Qt PDF writer for *output*, as the stock Print to PDF of every view sets it up (no printer)."""
    from PySide6 import QtGui, QtPrintSupport  # noqa: PLC0415

    printer = QtPrintSupport.QPrinter(QtPrintSupport.QPrinter.ScreenResolution)
    printer.setOutputFormat(QtPrintSupport.QPrinter.PdfFormat)
    printer.setPageOrientation(QtGui.QPageLayout.Landscape)
    printer.setOutputFileName(output)
    printer.setCreator("FoamCAD")
    doc = FoamApp.ActiveDocument
    printer.setDocName(doc.Label if doc is not None else "FoamCAD")
    return printer


def _sheet_document(sheet, table):  # pragma: no cover - GUI host
    """The spreadsheet's filled range as a text table, the layout the stock spreadsheet Print to PDF writes: row and
    column headers, then each cell's shown text with its font, colours and alignment."""
    from PySide6 import QtCore, QtGui  # noqa: PLC0415

    cells = [cell_index(a) for a in sheet.getNonEmptyCells()]
    rows = max((r for r, _c in cells), default=0)
    cols = max((c for _r, c in cells), default=0)
    model = table.model()
    doc = QtGui.QTextDocument()
    doc.setDocumentMargin(10)
    cursor = QtGui.QTextCursor(doc)
    fmt = QtGui.QTextTableFormat()
    fmt.setCellSpacing(0.0)
    fmt.setCellPadding(2.0)
    widths = [QtGui.QTextLength(QtGui.QTextLength.FixedLength, 30.0)]
    for col in range(cols + 1):
        try:
            width = float(sheet.getColumnWidth(str(model.headerData(col, QtCore.Qt.Horizontal))))
        except Exception:  # noqa: BLE001 - the default width
            width = 100.0
        widths.append(QtGui.QTextLength(QtGui.QTextLength.FixedLength, width))
    fmt.setColumnWidthConstraints(widths)
    bold = QtGui.QTextCharFormat()
    font = bold.font()
    font.setBold(True)
    bold.setFont(font)
    shade = QtGui.QTextCharFormat()
    shade.setBackground(QtGui.QBrush(QtGui.QColor("#f0f0f0")))
    grid = cursor.insertTable(rows + 2, cols + 2, fmt)
    for row in range(rows + 1):
        cell = grid.cellAt(row + 1, 0)
        cell.setFormat(shade)
        cell.firstCursorPosition().insertText(str(model.headerData(row, QtCore.Qt.Vertical)), bold)
    for col in range(cols + 1):
        cell = grid.cellAt(0, col + 1)
        cell.setFormat(shade)
        at = cell.firstCursorPosition()
        block = at.blockFormat()
        block.setAlignment(QtCore.Qt.AlignHCenter)
        at.setBlockFormat(block)
        at.insertText(str(model.headerData(col, QtCore.Qt.Horizontal)), bold)
    for row, col in cells:
        index = model.index(row, col)
        text = model.data(index, QtCore.Qt.DisplayRole)
        char = QtGui.QTextCharFormat()
        for role, apply in ((QtCore.Qt.FontRole, char.setFont),
                            (QtCore.Qt.ForegroundRole, lambda v: char.setForeground(QtGui.QBrush(v))),
                            (QtCore.Qt.BackgroundRole, lambda v: char.setBackground(QtGui.QBrush(v)))):
            value = model.data(index, role)
            if value is not None:
                try:
                    apply(value)
                except Exception:  # noqa: BLE001 - a role the writer cannot take is left out
                    pass
        at = grid.cellAt(row + 1, col + 1).firstCursorPosition()
        align = model.data(index, QtCore.Qt.TextAlignmentRole)
        if align is not None:
            block = at.blockFormat()
            try:
                block.setAlignment(QtCore.Qt.AlignmentFlag(int(align)) & QtCore.Qt.AlignHorizontal_Mask)
                at.setBlockFormat(block)
            except Exception:  # noqa: BLE001
                pass
        at.insertText("" if text is None else str(text), char)
    return doc


def write_window_pdf(kind: str, view, widget, output: str) -> None:  # pragma: no cover - GUI host
    """BUG-3292: write a window that is not a 3D view to the PDF *output*, with what the stock Print to PDF of that
    window writes and no file dialog: a drawing page through TechDraw's own PDF export, a spreadsheet as its filled
    cells, a text window as its text, any other window as its picture on a landscape page."""
    from PySide6 import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    if os.path.exists(output):
        os.remove(output)  # Done replaces the file; a failed write must not leave the old one looking new
    table = widget.findChild(QtWidgets.QTableView) if widget is not None else None
    if kind == "page":
        import TechDrawGui  # noqa: PLC0415

        TechDrawGui.exportPageAsPdf(view.getPage(), output)
    elif kind == "sheet" and table is not None:
        _sheet_document(view.getSheet(), table).print_(_pdf_printer(output))
    else:
        text = None
        if widget is not None:
            text = widget.findChild(QtWidgets.QPlainTextEdit) or widget.findChild(QtWidgets.QTextEdit)
        if text is not None:
            text.document().print_(_pdf_printer(output))
        elif widget is not None:
            printer = _pdf_printer(output)
            picture = widget.grab()
            painter = QtGui.QPainter()
            if not painter.begin(printer):
                raise ValueError(tr("{path} could not be written.").format(path=output))
            try:
                page = QtCore.QRect(0, 0, printer.width(), printer.height())
                size = picture.size().scaled(page.size(), QtCore.Qt.KeepAspectRatio)
                painter.drawPixmap(QtCore.QRect(QtCore.QPoint(0, 0), size), picture)
            finally:
                painter.end()
        else:
            raise ValueError(tr("There is no window to write."))
    if not os.path.isfile(output) or os.path.getsize(output) == 0:
        raise ValueError(tr("{path} could not be written.").format(path=output))


def _active_window():  # pragma: no cover - GUI host
    """(MDI view object, its widget) of the window in front; (None, None) when none is open. BUG-5114: no widget when the
    tab shown is not that view's own (an undocked window)."""
    try:
        view = FoamGui.activeView()
    except Exception:  # noqa: BLE001 - no document open
        view = None
    try:
        from PySide6 import QtWidgets  # noqa: PLC0415

        window = FoamGui.getMainWindow()
        area = window.findChild(QtWidgets.QMdiArea)
        tab = current_tab(area)
        widget = tab.widget() if window.getWindows()[area.subWindowList().index(tab)] is view else None
    except Exception:  # noqa: BLE001
        widget = None
    return view, widget


def pdf_dialog():  # pragma: no cover - GUI host
    """BUG-3284 / BUG-3292: the ribbon's Print to PDF opens FoamCAD's form (`pdf_form`) on every window, never a
    file dialog: a 3D view is written as its picture (`write_view_pdf`), a drawing page, a spreadsheet or any other
    window as its stock Print to PDF writes it (`write_window_pdf`). With no window open the stock command runs."""
    view = active_view()
    if view is not None:
        return pdf_form(lambda output: write_view_pdf(view, output), tr("the 3D view"))
    window, widget = _active_window()
    kind = pdf_kind(window)
    if not kind or (kind != "page" and widget is None):
        return FoamGui.runCommand("Std_PrintPdf")
    what = {"page": tr("the drawing page"), "sheet": tr("the spreadsheet")}.get(kind, tr("the window"))
    return pdf_form(lambda output: write_window_pdf(kind, window, widget, output), what)


def print_dialog():  # pragma: no cover - GUI host
    """BUG-3212: the ribbon's Print. On a 3D view, FoamCAD's print form (`print_form`). Any other view (a drawing
    page, a spreadsheet) keeps the stock Std_Print and its system print dialog, as Ctrl+P always does."""
    view = active_view()
    if view is None:
        return FoamGui.runCommand("Std_Print")
    return print_form(lambda name, output: print_view(view, name, output), tr("the 3D view"))


def turntable_step(view, camera, position, orientation, capture):
    """One turntable frame: move the camera, render the view with it, then *capture* the image (BUG-2434).

    The camera fields alone only schedule a redraw for the next event-loop turn, which never comes
    inside the loop, so a GrabFramebuffer capture saved the unmoved picture. ``view.redraw()`` (stock
    View3DInventorPy) renders the scene with the moved camera before *capture* runs."""
    camera.position.setValue(position)
    camera.orientation.setValue(orientation)
    view.redraw()
    return capture()


def run_turntable(folder: str, stem: str, frames: int, degrees: float, size, background: str,
                  view=None, progress=None) -> list[str]:
    """Orbit the camera about the vertical axis, saving one PNG per step; restores the camera."""
    view = view or active_view()
    if view is None:
        raise ValueError(tr("Open a 3D view first."))
    angles = capture.turntable_angles(frames, degrees)
    paths = capture.turntable_names(folder, stem, frames)
    if not os.path.isdir(folder):
        raise ValueError(tr("The folder {folder} does not exist.").format(folder=folder))
    from pivy import coin

    camera = view.getCameraNode()
    # BUG-2434: copies -- pivy's getValue() returns the field's own value, which each frame's write changes, so
    # the turns compounded (frame 3 at 0+60+120 = 180 degrees looked like frame 1 on a symmetric part).
    start_position = coin.SbVec3f(*camera.position.getValue().getValue())
    start_orientation = coin.SbRotation(*camera.orientation.getValue().getValue())
    start_text = view.getCamera()
    focus = start_position + start_orientation.multVec(coin.SbVec3f(0, 0, -1)) * camera.focalDistance.getValue()
    offset = start_position - focus
    written = []
    hold = scene_capture().held_effects()  # PLAN-028: the orbit is no navigation, the effects stay on
    try:
        for index, (angle, path) in enumerate(zip(angles, paths)):
            turn = coin.SbRotation(coin.SbVec3f(0, 0, 1), float(angle) * 3.141592653589793 / 180.0)
            turntable_step(view, camera, focus + turn.multVec(offset), start_orientation * turn,
                           lambda path=path: save_image(path, size, background, view))
            written.append(path)
            if progress is not None:
                progress(index + 1, len(paths))
    finally:
        hold.__exit__(None, None, None)
        view.setCamera(start_text)
        view.redraw()
    return written


class _ViewsCommand(_FoamCADCommand):
    menu_text = ""
    tool_tip = ""
    icon_key = "whatsthis"

    def GetResources(self):  # noqa: N802 - FoamCAD API
        resources = super().GetResources()
        resources["Pixmap"] = icon_path(self.icon_key)
        return resources

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return active_view() is not None

    def unavailable_reason(self):
        """Why `IsActive` is false now (the ribbon, Find Command and shortcuts all say this); "" when it can run."""
        return "" if self.IsActive() else "open a document with a 3D view first"


def build_views_dialog(window=None):  # pragma: no cover - GUI host
    """List of saved views: Restore (double-click), Rename, Delete."""
    from PySide import QtCore, QtWidgets

    dialog = QtWidgets.QDialog(window or FoamGui.getMainWindow())
    dialog.setObjectName("FoamCADNamedViews")
    dialog.setWindowTitle(tr("Named views"))
    layout = QtWidgets.QVBoxLayout(dialog)
    listing = QtWidgets.QListWidget(dialog)
    listing.setObjectName("FoamCADNamedViewsList")
    note = QtWidgets.QLabel("", dialog)
    note.setObjectName("FoamCADNamedViewsNote")  # BUG-3414: every control has a name the input tools can address
    note.setWordWrap(True)
    row = QtWidgets.QHBoxLayout()
    buttons = {label: QtWidgets.QPushButton(tr(label), dialog) for label in ("Restore", "Rename", "Delete")}
    close = QtWidgets.QPushButton(tr("Close"), dialog)
    for label, button in (*buttons.items(), ("Close", close)):
        button.setObjectName("FoamCADNamedViews" + label)
        row.addWidget(button)
    for widget in (listing,):
        layout.addWidget(widget)
    layout.addWidget(note)
    layout.addLayout(row)

    def doc():
        return FoamApp.ActiveDocument

    def refill(*_args):
        item = listing.currentItem()
        picked = item.text() if item is not None else None
        listing.clear()
        for name in view_names(doc()):
            listing.addItem(name)
            if name == picked:
                listing.setCurrentRow(listing.count() - 1)
        if not listing.count():
            note.setText(tr("No saved views yet. Use Save View to keep the current camera."))
        else:
            note.setText(tr("Double-click a view to restore it."))

    def current():
        item = listing.currentItem()
        return item.text() if item is not None else None

    def on_restore(*_args):
        name = current()
        if name is None:
            note.setText(tr("Pick a view first."))
            return
        try:
            restore_view(name)
            note.setText(tr("Restored {name}.").format(name=name))
        except ValueError as exc:
            note.setText(kernel_words(exc))

    def rename_to(new):
        name = current()
        if left():
            return
        if name is None:
            raise ValueError(tr("Pick a view first."))
        new = named_views.clean_name(new, existing=[n for n in view_names(doc()) if n != name])
        invoke("CAD.CAMERA.SET", then=refill, name=new, rename_from=name)  # BUG-2855: one undo step

    def on_rename():
        name = current()
        if name is None:
            note.setText(tr("Pick a view first."))
            return
        from .options_host import document_left  # noqa: PLC0415

        before = FoamApp.ActiveDocument  # BUG-5047
        new, ok = QtWidgets.QInputDialog.getText(dialog, tr("Rename view"), tr("New name:"), text=name)
        if ok and not document_left(before):
            try:
                rename_to(new)
            except ValueError as exc:
                note.setText(kernel_words(exc))

    def delete_current():
        name = current()
        if left():
            return
        if name is None:
            raise ValueError(tr("Pick a view first."))
        invoke("CAD.CAMERA.DELETE", then=refill, name=name)  # BUG-2855: one undo step

    def on_delete():
        try:
            delete_current()
        except ValueError as exc:
            note.setText(kernel_words(exc))

    listing.itemDoubleClicked.connect(on_restore)
    buttons["Restore"].clicked.connect(on_restore)
    buttons["Rename"].clicked.connect(on_rename)
    buttons["Delete"].clicked.connect(on_delete)
    close.clicked.connect(dialog.accept)
    opened_on = doc()
    from .doc_scoped import belong  # noqa: PLC0415

    left = belong(dialog, dialog.reject)  # F-12-16

    def follow():
        """BUG-3217: views saved, renamed or deleted elsewhere (Save View, Structure, MCP, Undo) show while open."""
        if not dialog.isVisible():
            return
        if opened_on is not None and opened_on not in FoamApp.listDocuments().values():
            dialog.reject()  # M7 D-B065-5: the dialog closes with the document it was opened on
            return
        shown = [listing.item(i).text() for i in range(listing.count())]
        if shown != view_names(doc()):
            refill()

    watch = QtCore.QTimer(dialog)
    watch.setInterval(500)
    watch.timeout.connect(follow)
    watch.start()
    dialog._foamcad = {"list": listing, "note": note, "restore": on_restore, "rename_to": rename_to,
                       "delete": delete_current, "refill": refill}
    refill()
    return dialog


class NamedViews(_ViewsCommand):
    menu_text = "Named Views"
    tool_tip = "Restore, rename or delete the camera views saved in this document"
    icon_key = "namedviews"

    def Activated(self):  # noqa: N802 - FoamCAD API
        dialog = build_views_dialog()
        dialog.setModal(False)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()  # P24-W4CELLS-009: the keyboard moves to the dialog, so one Esc closes it
        _OPEN.append(dialog)


_OPEN: list = []


def free_view_name(existing) -> str:
    """The first "View N" not in *existing* (BUG-4793: the count + 1 could name a saved view)."""
    used = {str(name).casefold() for name in existing}
    return next(name for name in (tr("View {number}").format(number=n) for n in range(1, len(used) + 2))
                if name.casefold() not in used)


class SaveNamedView(_ViewsCommand):
    menu_text = "Save View"
    tool_tip = "Save the current camera (angle, zoom, perspective or orthographic) under a name"
    icon_key = "saveview"

    def Activated(self):  # noqa: N802 - FoamCAD API
        from PySide import QtWidgets

        from .options_host import document_left  # noqa: PLC0415

        doc = FoamApp.ActiveDocument
        existing = view_names(doc)
        name, ok = QtWidgets.QInputDialog.getText(FoamGui.getMainWindow(), tr("Save view"), tr("View name:"),
                                                  text=free_view_name(existing))
        if not ok or document_left(doc):  # BUG-5047
            return

        def saved(result):
            if result is not None and result.succeeded:
                user_message(tr("[FoamCAD] Saved view {saved!r} ({count} in this document)\n").format(
                                 saved=name, count=len(view_names(doc))))

        try:
            name = named_views.clean_name(name, existing=[])
            used = next((view for view in existing if view.casefold() == name.casefold()), None)
            if used is not None:  # BUG-4793: the saved view was replaced without a word
                answer = QtWidgets.QMessageBox.question(
                    FoamGui.getMainWindow(), tr("Save view"),
                    tr("A view named {name!r} already exists. Replace it?").format(name=used),
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
                if answer != QtWidgets.QMessageBox.Yes or document_left(doc):
                    return
                name = used
            save_view(name, then=saved)
        except ValueError as exc:
            user_warning(tr("[FoamCAD] Save View: {exc}\n").format(exc=kernel_words(exc)))


def build_capture_dialog(window=None, turntable: bool = False):  # pragma: no cover - GUI host
    """Size, background and file (and frame count for a turntable)."""
    from PySide import QtWidgets

    dialog = QtWidgets.QDialog(window or FoamGui.getMainWindow())
    dialog.setObjectName("FoamCADTurntable" if turntable else "FoamCADCaptureImage")
    dialog.setWindowTitle(tr("Turntable capture") if turntable else tr("Capture image"))
    form = QtWidgets.QFormLayout(dialog)
    size = QtWidgets.QComboBox(dialog)
    for label, _value in capture.RESOLUTION_PRESETS:
        size.addItem(tr(label))  # read by index
    size.addItem(tr("Custom"))
    width = QtWidgets.QSpinBox(dialog)
    height = QtWidgets.QSpinBox(dialog)
    for spin, value in ((width, 1920), (height, 1080)):
        spin.setRange(capture.MIN_SIDE, capture.MAX_SIDE)
        spin.setValue(value)
    background = _choice_combo(dialog)
    background.addItems(capture.BACKGROUNDS)
    path = QtWidgets.QLineEdit(dialog)
    browse = QtWidgets.QPushButton(tr("Browse..."), dialog)
    path_row = QtWidgets.QHBoxLayout()
    path_row.addWidget(path)
    path_row.addWidget(browse)
    frames = QtWidgets.QSpinBox(dialog)
    frames.setRange(2, 720)
    frames.setValue(36)
    message = QtWidgets.QLabel("", dialog)
    message.setWordWrap(True)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
    form.addRow(tr("Size"), size)
    form.addRow(tr("Width"), width)
    form.addRow(tr("Height"), height)
    form.addRow(tr("Background"), background)
    video = QtWidgets.QCheckBox(tr("Also make an MP4 video"), dialog)
    video.setObjectName("FoamCADTurntable_video")
    fps = QtWidgets.QSpinBox(dialog)
    fps.setObjectName("FoamCADTurntable_fps")
    fps.setRange(1, 240)
    fps.setValue(24)
    fps.setSuffix(" frames/s")
    encoder = capture.find_encoder() if turntable else None
    if encoder is None:  # BUG-1072: ffmpeg is not shipped; an animated GIF needs nothing extra
        video.setText(tr("Also make an animated GIF"))
    video.setChecked(encoder is not None)
    video.setToolTip(tr("Joins the numbered images with ffmpeg: {encoder}").format(encoder=encoder) if encoder else
                     tr("No video encoder (ffmpeg) found, so the images can be joined into an animated GIF "
                     "(longest side %d px). Put ffmpeg on the PATH to get an MP4 instead.") % capture.GIF_MAX_SIDE)
    fps.setEnabled(video.isChecked())
    video.toggled.connect(fps.setEnabled)
    if turntable:
        form.addRow(tr("Frames (360 degrees)"), frames)
        form.addRow(video)
        form.addRow(tr("Video speed"), fps)
        path.setPlaceholderText(tr("Folder; files are named turntable_001.png ..."))
        form.addRow(tr("Folder"), path_row)
    else:
        path.setPlaceholderText(tr("image.png (PNG for a transparent background)"))
        form.addRow(tr("File"), path_row)
        for widget in (frames, video, fps):  # M7 D-B068-4: turntable-only controls, outside the layout here
            widget.hide()
    form.addRow(message)
    form.addRow(buttons)

    def chosen_size():
        index = size.currentIndex()
        if index < len(capture.RESOLUTION_PRESETS):
            return capture.RESOLUTION_PRESETS[index][1]
        return (width.value(), height.value())

    def on_size(index):
        preset = capture.RESOLUTION_PRESETS[index][1] if index < len(capture.RESOLUTION_PRESETS) else None
        custom = index >= len(capture.RESOLUTION_PRESETS)
        if preset:
            width.setValue(min(preset[0], capture.MAX_SIDE))
            height.setValue(min(preset[1], capture.MAX_SIDE))
        width.setEnabled(custom)
        height.setEnabled(custom)

    def on_browse():
        try:
            from .options_host import file_dialog  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat import path
            from options_host import file_dialog  # type: ignore[no-redef]  # noqa: PLC0415
        if turntable:
            picked = file_dialog("folder", dialog, tr("Turntable folder"), key="image", name=path.text())
        else:
            picked = file_dialog("save", dialog, tr("Save image"), "PNG (*.png);;JPEG (*.jpg);;BMP (*.bmp)",
                                 key="image", name=path.text())
        if picked:
            path.setText(picked)

    busy = {"encoding": False}

    def finish_turntable(done, movie, error):
        """Runs on the GUI thread, from the encoder's QProcess signal (BUG-2190)."""
        busy["encoding"] = False
        buttons.setEnabled(True)
        if error:
            message.setText(error)
            return
        done = [*done, movie]
        message.setText(tr("Wrote {count} images and {movie}.").format(count=len(done) - 1, movie=movie))
        dialog.result_paths = done
        dialog.accept()

    def run():
        if busy["encoding"]:
            return
        try:
            target = path.text().strip()
            if not target:
                raise ValueError(tr("Choose where to save.") )
            if turntable:
                done = run_turntable(target, "turntable", frames.value(), 360.0, chosen_size(),
                                     background.currentText())
                message.setText(tr("Wrote {count} images to {target}.").format(count=len(done), target=target))
                if video.isChecked() and encoder:
                    # ffmpeg runs as a QProcess; the dialog stays open and accepts when it finishes
                    busy["encoding"] = True
                    buttons.setEnabled(False)
                    message.setText(tr("Wrote {count} images to {target}. Making the video...").format(
                                        count=len(done), target=target))
                    try:
                        dialog._foamcad_encoder = capture.start_video(
                            target, "turntable", len(done), fps.value(), encoder,
                            lambda movie, error: finish_turntable(done, movie, error), parent=dialog)
                    except (ValueError, OSError):
                        busy["encoding"] = False
                        buttons.setEnabled(True)
                        raise
                    return
                if video.isChecked():
                    movie = capture.make_gif(target, "turntable", len(done), fps.value())
                    done = [*done, movie]
                    message.setText(tr("Wrote {count} images and {movie}.").format(count=len(done) - 1, movie=movie))
            else:
                save_image(target, chosen_size(), background.currentText())
                message.setText(tr("Saved {target}.").format(target=target))
            dialog.result_paths = done if turntable else [target]
            dialog.accept()
        except (ValueError, OSError) as exc:
            message.setText(kernel_words(exc))

    size.currentIndexChanged.connect(on_size)
    browse.clicked.connect(on_browse)
    buttons.accepted.connect(run)
    buttons.rejected.connect(dialog.reject)
    on_size(0)
    size.setCurrentIndex(2)
    dialog._foamcad = {"size": size, "width": width, "height": height, "background": background,
                       "path": path, "frames": frames, "message": message, "run": run, "video": video, "fps": fps}
    return dialog


def _exec(dialog):  # pragma: no cover - GUI host
    return (getattr(dialog, "exec", None) or dialog.exec_)()


class CaptureImage(_ViewsCommand):
    menu_text = "Capture Image"
    tool_tip = ("Save the 3D view as an image at a chosen size, with a white, black, transparent or "
                "current background (transparent needs PNG)")
    icon_key = "screenshot"

    def Activated(self):  # noqa: N802 - FoamCAD API
        _exec(build_capture_dialog())


class Turntable(_ViewsCommand):
    menu_text = "Turntable"
    tool_tip = "Orbit the camera 360 degrees about the vertical axis and save one numbered PNG per step"
    icon_key = "turntable"

    def Activated(self):  # noqa: N802 - FoamCAD API
        _exec(build_capture_dialog(turntable=True))


def align_reference(picks) -> str:
    """What Align to Selection turns the view square to, from `picks` [(object name, [sub-element names])].

    The first picked face ("Box.Face3"), else a whole picked object ("Box": its placement), else the first picked
    element (an edge or vertex, which `view_tools._plane` refuses with the reason); "" with nothing picked.
    """
    picks = [(str(name), [str(sub) for sub in subs or ()]) for name, subs in picks]
    for name, subs in picks:
        for sub in subs:
            if sub.startswith("Face"):
                return "%s.%s" % (name, sub)
    for name, subs in picks:
        if not subs:
            return name
    for name, subs in picks:
        return "%s.%s" % (name, subs[0])
    return ""


class AlignToSelection(_ViewsCommand):
    """BUG-2778: look square at the picked face, the same camera MCP ``view_set align_to`` sets."""

    menu_text = "Align to Selection"
    tool_tip = "Turn the view to look straight at the selected planar face (or along the selected object's Z)"
    icon_key = "alignview"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return active_view() is not None and FoamGui.Selection.hasSelection("", 1)

    def unavailable_reason(self):
        if active_view() is None:
            return "open a document with a 3D view first"
        return "" if self.IsActive() else "select a planar face (or an object) first"

    def Activated(self):  # noqa: N802 - FoamCAD API
        try:
            from .view_tools import _plane
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from view_tools import _plane  # type: ignore[no-redef]
        doc, view = FoamApp.ActiveDocument, active_view()
        if doc is None or view is None:
            return
        picks = [(sel.ObjectName, sel.SubElementNames) for sel in FoamGui.Selection.getSelectionEx(doc.Name)]
        reference = align_reference(picks)
        if not reference:
            user_warning(tr("[FoamCAD] Align to Selection: select a planar face or an object first.\n"))
            return
        try:
            _point, _normal, rotation = _plane(doc, reference)
        except Exception as exc:  # noqa: BLE001 - CadApiError: not planar, not a face; said, not raised
            user_warning(tr("[FoamCAD] Align to Selection: %s\n") % kernel_words(exc))
            return
        view.setCameraOrientation(rotation)


class CheckForUpdates(_FoamCADCommand):
    menu_text = "Check for Updates"
    tool_tip = ("Look for a newer FoamCAD at the feed address set in Options. Off by default; "
                "FoamCAD never checks by itself")
    icon_key = "refresh"

    def GetResources(self):  # noqa: N802 - FoamCAD API
        resources = super().GetResources()
        resources["Pixmap"] = icon_path(self.icon_key)
        return resources

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return True

    def Activated(self):  # noqa: N802 - FoamCAD API
        from PySide import QtWidgets

        from . import update_check

        group = FoamApp.ParamGet(PREF_PATH)
        try:
            current = update_check.installed_version(FoamApp.ConfigGet)
        except ImportError:  # pragma: no cover
            current = "0"
        if getattr(type(self), "_checking", False):
            return None
        type(self)._checking = True

        def show(result):  # runs on the GUI thread (queued signal from the worker, BUG-2191)
            type(self)._checking = False
            text = result["message"] + (tr("\n\nDownload: {url}").format(url=result['url'])
                                        if result.get("url") else "")
            QtWidgets.QMessageBox.information(FoamGui.getMainWindow(), tr("Check for updates"), text)
            self.last_result = result

        self._relay = update_check.check_async(
            group.GetBool("UpdateCheckEnabled", False) or update_check.installer_opt_in(),
            group.GetString("UpdateFeedUrl", ""), current, show)
        return None


COMMANDS = {
    "FoamCAD_NamedViews": NamedViews,
    "FoamCAD_SaveNamedView": SaveNamedView,
    "FoamCAD_CaptureImage": CaptureImage,
    "FoamCAD_Turntable": Turntable,
    "FoamCAD_CheckForUpdates": CheckForUpdates,
    "FoamCAD_AlignToSelection": AlignToSelection,
}


def _choice_combo(parent):  # pragma: no cover - GUI
    """BUG-2459: a combo of fixed words, drawn as tr(word) and read (currentText/setCurrentText/findText) as the
    word itself; readers connect currentIndexChanged, never currentTextChanged (options_host.choice_combo)."""
    try:
        from .options_host import choice_combo  # noqa: PLC0415
    except ImportError:
        from options_host import choice_combo  # type: ignore[no-redef]  # noqa: PLC0415
    return choice_combo(parent)
