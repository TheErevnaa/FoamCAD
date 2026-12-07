# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-4467, Ctrl+P (Std_Print) to Microsoft Print to PDF writes the file and
says "Printed to <file>".

R29 (ERE-3, build 18aa327e2a) saw "Printing: opening the print dialog..." and "Printing cancelled", but never
"Printed to ..." and no PDF: the driver's own Save box picked a file FoamCAD never learned. Now, for a printer that
asks for its file (port PORTPROMPT:), FoamCAD asks for it with its own save dialog, has the driver write there, and
says "Printed to <file>" once the file is written.

On Windows the system print dialog is the native PrintDlgEx, which a check cannot answer. FOAMCAD_PRINT_WITHOUT_DIALOG
names the printer that dialog would return and runs everything after its Print button: the same Std_Print command,
progress messages, FoamCAD's save dialog (a Qt dialog here: Dialog/DontUseNativeDialog), the driver's write and the
final message. Cases: print to a new PDF; cancel the save dialog (nothing written, "Printing cancelled").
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

PRINTER = "Microsoft Print to PDF"
#: How long one Std_Print may hold the GUI thread before the check closes this process's own native dialogs (a print
#: dialog or a driver Save box would mean the path under test did not run) and records them.
NATIVE_DIALOG_LIMIT_S = 60.0


def _trace_path():
    return Path(os.environ.get("FOAMCAD_CHECK_TRACE") or Path(tempfile.gettempdir()) / "print_to_pdf_trace.txt")


def trace(text):
    with open(_trace_path(), "a", encoding="utf-8") as handle:
        handle.write("%s %s\n" % (time.strftime("%H:%M:%S"), text))


def _own_windows():
    """(hwnd, class, title, visible) of this process's top-level windows (Win32)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    pid, found = os.getpid(), []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            cls, title = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            user32.GetWindowTextW(hwnd, title, 256)
            found.append((hwnd, cls.value, title.value, bool(user32.IsWindowVisible(hwnd))))
        return True

    user32.EnumWindows(proc(each), 0)
    return found


def close_native_dialogs_after(seconds, closed):
    """A thread that, after *seconds*, records and closes (WM_CLOSE) this process's visible native dialogs."""
    import ctypes
    import threading

    stop = threading.Event()

    def run():
        if stop.wait(seconds) or sys.platform != "win32":
            return
        windows = _own_windows()
        trace("native-dialog watchdog: own windows %r" % ([(c, t, v) for _h, c, t, v in windows],))
        for hwnd, cls, title, visible in windows:
            if visible and cls == "#32770":
                closed.append(title)
                ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE

    threading.Thread(target=run, daemon=True, name="print-check-native-watchdog").start()
    return stop


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtPrintSupport, QtWidgets

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    started = time.perf_counter()
    messages = []

    def note(text):
        text = str(text)
        if text and (not messages or messages[-1][1] != text):
            messages.append((round((time.perf_counter() - started) * 1000), text))

    def labels():
        return " | ".join(label.text() for label in window.statusBar().findChildren(QtWidgets.QLabel) if label.text())

    poller = QtCore.QTimer()
    poller.setInterval(20)
    poller.timeout.connect(lambda: (note(window.statusBar().currentMessage()), note(labels())))
    poller.start()
    window.statusBar().messageChanged.connect(note)

    def settle(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def seen(text):
        return any(text in message for _, message in messages)

    printers = list(QtPrintSupport.QPrinterInfo.availablePrinterNames())
    if PRINTER not in printers:
        print("[SKIP] no %r printer here (%s)" % (PRINTER, printers), flush=True)
        print("PRINT TO PDF: %d pass, %d fail" % (passed, failed), flush=True)
        return 0

    dialog_group = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Dialog")
    had_native = dialog_group.GetBool("DontUseNativeDialog", False)
    dialog_group.SetBool("DontUseNativeDialog", True)
    os.environ["FOAMCAD_PRINT_WITHOUT_DIALOG"] = PRINTER
    answers = []  # what the save dialog is answered with, one entry per Std_Print: a path or None (Cancel)
    asked = []

    shown = [None]
    stuck = set()

    def answer_save_dialog():
        visible = [(type(w).__name__, w.windowTitle()) for w in _qt_live.top_level_widgets() if w.isVisible()]
        if visible != shown[0]:
            shown[0] = visible
            trace("windows: %r" % (visible,))
        for widget in _qt_live.top_level_widgets():
            if isinstance(widget, QtWidgets.QFileDialog) and widget.isVisible() and answers:
                path = answers.pop(0)
                asked.append((widget.windowTitle(), widget.nameFilters()))
                if path is None:
                    trace("answer: Cancel")
                    widget.reject()
                    continue
                # as a person does it: the file name typed into the dialog's name field, then its Save button
                name_field = widget.findChild(QtWidgets.QLineEdit, "fileNameEdit")
                if name_field is not None:
                    name_field.setText(path)
                else:
                    widget.selectFile(path)
                buttons = widget.findChild(QtWidgets.QDialogButtonBox, "buttonBox")
                save = buttons.button(QtWidgets.QDialogButtonBox.Save) if buttons is not None else None
                trace("answer: %r (name field %s, Save button %s)" % (path, name_field is not None, save is not None))
                if save is not None and save.isEnabled():
                    save.click()
                else:
                    widget.accept()
            elif isinstance(widget, QtWidgets.QFileDialog) and widget.isVisible() and id(widget) not in stuck:
                stuck.add(id(widget))
                trace("a file dialog is still open after its answer: %r, name field %r"
                      % (widget.windowTitle(), getattr(widget.findChild(QtWidgets.QLineEdit, "fileNameEdit"),
                                                       "text", lambda: None)()))

    answerer = QtCore.QTimer()
    answerer.setInterval(100)
    answerer.timeout.connect(answer_save_dialog)
    answerer.start()

    folder = Path(tempfile.mkdtemp(prefix="foamcad_print_pdf_"))
    doc = FoamApp.newDocument("PrintToPdf")
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        doc.addObject("Part::Box", "Block")
        doc.recompute()
        FoamGui.activeDocument().activeView().viewIsometric()
        settle(0.5)

        # 1. print to a new PDF
        pdf = folder / "printed.pdf"
        native = str(pdf).replace("/", "\\")
        answers.append(str(pdf))
        del messages[:]
        closed = []
        trace("case 1: Std_Print, env %r" % os.environ.get("FOAMCAD_PRINT_WITHOUT_DIALOG"))
        watchdog = close_native_dialogs_after(NATIVE_DIALOG_LIMIT_S, closed)
        began = time.perf_counter()
        FoamGui.runCommand("Std_Print")
        returned_s = time.perf_counter() - began
        watchdog.set()
        trace("case 1: Std_Print returned after %.1f s; native dialogs closed %r" % (returned_s, closed))
        check("no native dialog was left to answer", not closed, closed)
        deadline = time.time() + 90
        while time.time() < deadline and not (seen("Printed to %s" % native) or seen("failed")):
            settle(0.1)
        done_s = time.perf_counter() - began
        data = pdf.read_bytes() if pdf.is_file() else b""
        for at, message in messages:
            print("  status @%d ms: %r" % (at, message), flush=True)
        check("FoamCAD asked for the file once (%s)" % (asked[-1:],), len(asked) == 1)
        check("'Printing: opening the print dialog' shown", seen("Printing: opening the print dialog"))
        check("'Printing to <file>...' shown while the driver writes", seen("Printing to %s" % native))
        check("'Printed to <file>' shown (%.1f s after Ctrl+P; Std_Print returned after %.1f s)"
              % (done_s, returned_s), seen("Printed to %s" % native), native)
        check("no failure message", not seen("failed"))
        check("the PDF was written (%d bytes)" % len(data), data.startswith(b"%PDF"), pdf)
        check("the file was written by the Microsoft driver", b"Microsoft" in data)
        order = [index for index, (_, message) in enumerate(messages)
                 if "Printing to %s" % native in message or "Printed to %s" % native in message]
        check("'Printed to' comes after the file appeared and after 'Printing to'",
              len(order) >= 2 and "Printing to" in messages[order[0]][1] and "Printed to" in messages[order[-1]][1])

        # 2. Cancel in the save dialog: nothing is written
        cancelled = folder / "never.pdf"
        answers.append(None)
        del messages[:]
        closed = []
        watchdog = close_native_dialogs_after(NATIVE_DIALOG_LIMIT_S, closed)
        FoamGui.runCommand("Std_Print")
        watchdog.set()
        check("no native dialog was left to answer (cancel case)", not closed, closed)
        settle(1.0)
        check("Cancel in the save dialog says 'Printing cancelled'", seen("Printing cancelled"))
        check("Cancel writes no file and starts no print", not cancelled.exists() and not seen("Printing to "))
        check("the save dialog was answered both times", len(asked) == 2 and not answers, (asked, answers))
    finally:
        answerer.stop()
        poller.stop()
        os.environ.pop("FOAMCAD_PRINT_WITHOUT_DIALOG", None)
        dialog_group.SetBool("DontUseNativeDialog", had_native)
        FoamApp.closeDocument(doc.Name)
        for path in folder.glob("*"):
            path.unlink(missing_ok=True)
        try:
            folder.rmdir()
        except OSError:
            pass
    print("PRINT TO PDF: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "print_to_pdf_gui_check"):
    sys.exit(main())
