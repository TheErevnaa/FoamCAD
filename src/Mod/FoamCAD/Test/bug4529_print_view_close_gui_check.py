# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4529: close a view under its print preview, its print dialog or its PDF file dialog; FoamCAD must survive.

Run through Distribution/gui_evidence.py on Windows with the "Microsoft Print to PDF" printer. The native print
dialog (PrintDlgEx) cannot be answered from inside FoamCAD, so each case that opens it starts a small PowerShell
UI Automation helper (written to TEMP from this file) that waits for the dialog and presses Cancel or Print; when
Print is pressed it also cancels a driver "Save Print Output As" box, should one appear.

The sheet and TechDraw views run in bug4529_print_view_close_pages_gui_check.py: all five in one session took over 1800 s.
Env: BUG4529_VIEWS = comma list of 3d,editor,graphviz,sheet,techdraw (default 3d,editor,graphviz), BUG4529_REPS (default 3),
BUG4529_CASES = comma list (default all):
  previewclose     Std_PrintPreview, close the view, repaint the open preview, close it (R31 crash: freed pages)
  closepreview_c   Std_PrintPreview, the preview's Print, close the view under the native dialog, Cancel
  closepreview_p   the same, answered Print
  closeprint_c     Std_Print, close the view under the native dialog, Cancel
  closeprint_p     the same, answered Print
  closepdf         Std_PrintPdf, close the view under the file dialog, then cancel the file dialog
  previewok        Std_PrintPreview with no close: the preview has pages and closes (regression)
Every case must end with the process alive, no dialog left open and the command returned (no hang).
"""
# gui_evidence long session: 1800 s -- 63 cases with real print dialogs, 8 to 17 s each
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

_PS1 = r'''
param([Parameter(Mandatory)][string]$Action, [string]$LogFile, [int]$WaitSec=40, [int]$DelaySec=2)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type -Namespace W -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, int m, IntPtr w, IntPtr l);'
$root = [System.Windows.Automation.AutomationElement]::RootElement
$sw = [Diagnostics.Stopwatch]::StartNew()
function Log($m) { Add-Content -Path $LogFile -Value ("{0} +{1,6:N2}s {2}" -f (Get-Date -Format 'HH:mm:ss.fff'), $sw.Elapsed.TotalSeconds, $m) }
# By caption, not by asking every window through UIA: a busy window of another program holds such a question up for
# 15 s (24 December 2026, ERE-2: the dialog was found after 15 or 30 s).
function Find-Print { $h = [SaveBox]::FindPrint(); if ($h -eq [IntPtr]::Zero) { return $null }; try { return [System.Windows.Automation.AutomationElement]::FromHandle($h) } catch { return $null } }
function Find-Named($el, $name, $type) {
  $c = New-Object System.Windows.Automation.AndCondition((New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, $name)), (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, $type)))
  return $el.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $c)
}
function Press($b) { $p = $null; if ($b.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$p)) { $p.Invoke() } else { [void][W.U]::SendMessage([IntPtr]$b.Current.NativeWindowHandle, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero) } }
# the driver's "Save Print Output As" box (#32770, in FoamCAD's process) is not reachable through UIA: find it with
# EnumWindows and cancel it with WM_COMMAND IDCANCEL. It can appear many seconds after Print.
Add-Type -TypeDefinition @"
using System; using System.Text; using System.Runtime.InteropServices;
public class SaveBox {
  public delegate bool P(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(P p, IntPtr l);
  [DllImport("user32.dll")] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  public static IntPtr Find() { IntPtr r = IntPtr.Zero; EnumWindows((h, l) => { var t = new StringBuilder(256); var c = new StringBuilder(64);
    GetWindowText(h, t, 256); GetClassName(h, c, 64);
    if (IsWindowVisible(h) && t.ToString() == "Save Print Output As" && c.ToString() == "#32770") { r = h; return false; } return true; }, IntPtr.Zero); return r; }
  public static IntPtr FindPrint() { IntPtr r = IntPtr.Zero; EnumWindows((h, l) => { var t = new StringBuilder(256); GetWindowText(h, t, 256);
    if (IsWindowVisible(h) && (t.ToString() == "Print" || t.ToString() == "FoamCAD - Print")) { r = h; return false; } return true; }, IntPtr.Zero); return r; }
}
"@
function Find-Save { return [SaveBox]::Find() }
$dlg = $null
while (-not $dlg -and $sw.Elapsed.TotalSeconds -lt $WaitSec) { $dlg = Find-Print; if (-not $dlg) { Start-Sleep -Milliseconds 150 } }
if (-not $dlg) { Log "NO-DIALOG"; exit 2 }
Log "DIALOG"
Start-Sleep -Seconds $DelaySec
if ($Action -eq 'cancel') {
  $b = Find-Named $dlg 'Cancel' ([System.Windows.Automation.ControlType]::Button)
  if (-not $b) { Log "NO-CANCEL"; exit 3 }
  Press $b; Log "CANCELLED"
} else {
  $combo = Find-Named $dlg 'Printer' ([System.Windows.Automation.ControlType]::ComboBox)
  if ($combo) {
    $cur = '?'; try { $cur = ($combo.GetCurrentPattern([System.Windows.Automation.SelectionPattern]::Pattern)).Current.GetSelection() | % { $_.Current.Name } } catch {}
    if (-not ($cur -contains 'Microsoft Print to PDF')) {
      $combo.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Expand(); Start-Sleep -Milliseconds 600
      $item = Find-Named $root 'Microsoft Print to PDF' ([System.Windows.Automation.ControlType]::ListItem)
      if (-not $item) { Log "NO-PDF-PRINTER"; exit 4 }
      $item.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select(); Start-Sleep -Milliseconds 500
    }
  }
  $b = Find-Named $dlg 'Print' ([System.Windows.Automation.ControlType]::Button)
  if (-not $b) { Log "NO-PRINT"; exit 5 }
  Press $b; Log "PRINTED"
}
$t0 = $sw.Elapsed.TotalSeconds
while ((Find-Print) -and ($sw.Elapsed.TotalSeconds - $t0) -lt 20) { Start-Sleep -Milliseconds 150 }
Log ("GONE=" + (-not (Find-Print)))
if ($Action -ne 'cancel') {
  $t0 = $sw.Elapsed.TotalSeconds; $sd = [IntPtr]::Zero
  while (($sd -eq [IntPtr]::Zero) -and ($sw.Elapsed.TotalSeconds - $t0) -lt 30) { $sd = Find-Save; if ($sd -eq [IntPtr]::Zero) { Start-Sleep -Milliseconds 250 } }
  if ($sd -ne [IntPtr]::Zero) { Start-Sleep -Milliseconds 500; [void][SaveBox]::PostMessage($sd, 0x0111, [IntPtr]2, [IntPtr]::Zero); Log "DRIVER-SAVE-BOX-CANCELLED" } else { Log "NO-DRIVER-SAVE-BOX" }
}
exit 0
'''

_EXPECTED = {"3d": "Gui::View3DInventor", "editor": "Gui::PythonEditorView", "graphviz": "Gui::GraphvizView",
             "sheet": "SpreadsheetGui::SheetView", "techdraw": "TechDrawGui::MDIViewPage"}
_ALL_CASES = ["previewclose", "closepreview_c", "closepreview_p", "closeprint_c", "closeprint_p", "closepdf",
              "previewok"]


def main(default_views="3d,editor,graphviz"):
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtPrintSupport, QtWidgets

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    if os.name != "nt":
        print("[SKIP] Windows only (native print dialog)", flush=True)
        return 0
    if "Microsoft Print to PDF" not in QtPrintSupport.QPrinterInfo.availablePrinterNames():
        print("[SKIP] no 'Microsoft Print to PDF' printer", flush=True)
        return 0

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    views = [v for v in os.environ.get("BUG4529_VIEWS", default_views).split(",") if v]
    cases = [c for c in os.environ.get("BUG4529_CASES", ",".join(_ALL_CASES)).split(",") if c]
    reps = int(os.environ.get("BUG4529_REPS", "3"))
    os.environ.pop("FOAMCAD_PRINT_WITHOUT_DIALOG", None)
    FoamApp.ParamGet("User parameter:BaseApp/Preferences/Dialog").SetBool("DontUseNativeDialog", True)
    work = Path(tempfile.mkdtemp(prefix="bug4529_"))
    ps1 = work / "bug4529_printdlg.ps1"
    ps1.write_text(_PS1, encoding="utf-8")
    messages = []

    def note(text):
        text = str(text)
        if text and (not messages or messages[-1] != text):
            messages.append(text)

    window.statusBar().messageChanged.connect(note)
    # MainWindow::showMessage sets a status-bar label, not the status bar's message: poll the labels as well
    status_poll = QtCore.QTimer()
    status_poll.setInterval(100)
    status_poll.timeout.connect(lambda: [note(label.text()) for label in window.statusBar().findChildren(QtWidgets.QLabel)])
    status_poll.start()

    def settle(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def mdi():
        return window.findChild(QtWidgets.QMdiArea)

    def active_kind():
        sub = mdi().activeSubWindow() if mdi() is not None else None
        return sub.widget().metaObject().className() if sub is not None and sub.widget() is not None else None

    def visible(kind):
        found = []
        for w in app.allWidgets():
            try:
                if isinstance(w, kind) and w.isVisible():
                    found.append(w)
            except RuntimeError:
                pass
        return found

    state = {}

    def build(view_kind):
        """Opens the view kind and makes it active; returns a function that closes it as a user or script would."""
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
        settle(0.3)
        state["sub"] = None
        if view_kind == "editor":
            macro = work / ("bug4529_%d.FCMacro" % int(time.time() * 1000))
            macro.write_text("# bug4529 print views\nprint('hello')\n" * 20, encoding="utf-8")
            FoamGui.open(str(macro))
            settle(1.0)
            # close this view's own sub-window: under a native dialog the MDI area may have no active sub-window
            sub = state["sub"] = mdi().currentSubWindow()  # also while another program is in front
            return lambda: sub.close()
        doc = FoamApp.newDocument("B4529V%d" % (int(time.time() * 1000) % 100000))
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        state["doc"] = doc.Name
        import Part
        block = doc.addObject("Part::Feature", "Block")
        block.Shape = Part.makeBox(40, 30, 20)
        doc.recompute()
        if view_kind == "3d":
            FoamGui.activeDocument().activeView().viewIsometric()
        elif view_kind == "graphviz":
            FoamGui.runCommand("Std_DependencyGraph")
            end = time.time() + 30
            while time.time() < end and not any(
                    v.scene() is not None and any(i.type() == 13 for i in v.scene().items())
                    for v in window.findChildren(QtWidgets.QGraphicsView)):
                settle(0.2)
            settle(0.5)
            sub = state["sub"] = mdi().currentSubWindow()  # also while another program is in front
            return lambda: sub.close()
        elif view_kind == "sheet":
            sheet = doc.addObject("Spreadsheet::Sheet", "Sheet")
            sheet.set("A1", "Length")
            sheet.set("B1", "40")
            doc.recompute()
            settle(0.3)
            FoamGui.activeDocument().getObject("Sheet").doubleClicked()
        elif view_kind == "techdraw":
            page = doc.addObject("TechDraw::DrawPage", "Page")
            template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
            template.Template = os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "Templates", "ISO",
                                             "A4_Landscape_blank.svg")
            page.Template = template
            view = doc.addObject("TechDraw::DrawViewPart", "View")
            page.addView(view)
            view.Source = [block]
            doc.recompute()
            settle(0.5)
            FoamGui.activeDocument().getObject("Page").doubleClicked()
        settle(1.0)
        return lambda: FoamApp.closeDocument(state["doc"])

    def start_helper(action, tag):
        log = work / ("%s.log" % tag.replace("/", "_").replace("#", "_"))
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1), "-Action", action,
             "-LogFile", str(log)],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return proc, log

    def helper_log(log):
        try:
            return log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    for view_kind in views:
        if view_kind == "graphviz":  # without it FoamCAD asks for its folder, and nobody answers
            folder = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Paths").GetString("Graphviz", "")
            if shutil.which("dot") is None and shutil.which("dot", path=folder or None) is None:
                check("graphviz: NOT RUN HERE, this PC has no Graphviz (dot.exe)", False)
                continue
        for rep in range(reps):
            for case in cases:
                tag = "%s/%s#%d" % (view_kind, case, rep)
                close = build(view_kind)
                kind = active_kind()
                for _try in range(3):  # Qt has no active sub-window while another program's window is in front
                    if app.activeWindow() is not None:
                        break
                    window.activateWindow()
                    settle(2.0)
                    kind = active_kind()
                if kind is None and app.activeWindow() is None:
                    kind = "none: another program's window is in front"
                check("%s: the %s view is active" % (tag, _EXPECTED[view_kind]), kind == _EXPECTED[view_kind], kind)
                if kind != _EXPECTED[view_kind]:
                    continue
                del messages[:]
                ctx = {"closed": False, "helper": None, "log": None, "pages": None, "repainted": False,
                       "notes": []}

                def do_close(ctx=ctx, close=close, tag=tag):
                    print("  %s: closing the view" % tag, flush=True)
                    ctx["closed"] = True
                    close()

                if case.startswith("closeprint"):
                    ctx["helper"], ctx["log"] = start_helper("cancel" if case.endswith("_c") else "print", tag)
                    QtCore.QTimer.singleShot(1500, do_close)
                    command = "Std_Print"
                elif case.startswith("closepreview"):
                    def press_print(ctx=ctx, case=case, tag=tag, do_close=do_close):
                        previews = visible(QtPrintSupport.QPrintPreviewDialog)
                        if not previews:
                            ctx["notes"].append("no preview to press Print in")
                            return
                        acts = [a for a in previews[0].findChildren(QtGui.QAction)
                                if a.text().replace("&", "") == "Print" or a.toolTip() == "Print"]
                        if not acts:
                            ctx["notes"].append("no Print action in the preview")
                            return
                        ctx["helper"], ctx["log"] = start_helper("cancel" if case.endswith("_c") else "print", tag)
                        QtCore.QTimer.singleShot(1500, do_close)
                        acts[0].trigger()   # runs the native dialog's modal loop until the helper answers it
                    QtCore.QTimer.singleShot(1500, press_print)
                    command = "Std_PrintPreview"
                elif case == "previewclose":
                    def repaint_preview(ctx=ctx):
                        for dlg in visible(QtPrintSupport.QPrintPreviewDialog):
                            widget = dlg.findChild(QtPrintSupport.QPrintPreviewWidget)
                            if widget is not None:
                                ctx["pages"] = widget.pageCount()
                                for v in widget.findChildren(QtWidgets.QGraphicsView):
                                    v.viewport().repaint()   # plays the preview pages (freed in R31)
                                widget.zoomIn()
                                for v in widget.findChildren(QtWidgets.QGraphicsView):
                                    v.viewport().repaint()
                                ctx["repainted"] = True
                    QtCore.QTimer.singleShot(1500, do_close)
                    QtCore.QTimer.singleShot(3000, repaint_preview)
                    command = "Std_PrintPreview"
                elif case == "closepdf":
                    QtCore.QTimer.singleShot(1500, do_close)
                    command = "Std_PrintPdf"
                else:   # previewok
                    def count_pages(ctx=ctx):
                        for dlg in visible(QtPrintSupport.QPrintPreviewDialog):
                            widget = dlg.findChild(QtPrintSupport.QPrintPreviewWidget)
                            if widget is not None:
                                ctx["pages"] = widget.pageCount()
                    QtCore.QTimer.singleShot(1500, count_pages)
                    command = "Std_PrintPreview"

                # the reaper closes what a case leaves open once its native dialog was answered: a file dialog
                # after the view closed, a preview a little later. A modal preview (exec) holds runCommand until
                # then; a dialog still open at the deadline is a hang.
                started = time.time()
                deadline = started + 45

                def reap(ctx=ctx, case=case, started=started):
                    now = time.time()
                    if now - started > 40:   # a modal dialog nobody can see holds runCommand: a hang
                        for w in app.allWidgets():
                            try:
                                if isinstance(w, (QtPrintSupport.QPrintPreviewDialog, QtWidgets.QFileDialog)):
                                    ctx["notes"].append("HUNG: %s visible=%s" % (type(w).__name__, w.isVisible()))
                                    w.reject()
                            except RuntimeError:
                                pass
                        return
                    if ctx["helper"] is not None and ctx["helper"].poll() is None:
                        return
                    if case == "closepdf" and ctx["closed"]:
                        for w in visible(QtWidgets.QFileDialog):
                            if now - started > 3.0:
                                w.reject()
                        return
                    if now - started < (4.0 if case in ("previewclose", "previewok") else 2.0):
                        return
                    if case.startswith("closepreview") and not ctx["closed"]:
                        return
                    for w in visible(QtPrintSupport.QPrintPreviewDialog):
                        w.reject()

                reaper = QtCore.QTimer()
                reaper.setInterval(250)
                reaper.timeout.connect(reap)
                reaper.start()
                t = time.perf_counter()
                FoamGui.runCommand(command)
                returned = time.perf_counter() - t
                while time.time() < deadline and (
                        (ctx["helper"] is not None and ctx["helper"].poll() is None)
                        or visible(QtPrintSupport.QPrintPreviewDialog) or visible(QtWidgets.QFileDialog)
                        or (case.startswith("close") and not ctx["closed"])):
                    settle(0.2)
                settle(0.8)
                reaper.stop()
                left = [type(w).__name__ for w in visible(QtPrintSupport.QPrintPreviewDialog)
                        + visible(QtPrintSupport.QPrintDialog) + visible(QtWidgets.QFileDialog)]
                log = helper_log(ctx["log"]) if ctx["log"] is not None else ""
                print("  %s: command returned after %.1f s; helper log: %s; status: %s; notes: %s"
                      % (tag, returned, log.replace(chr(10), " | ").strip(), messages[-3:], ctx["notes"]), flush=True)
                check("%s: no hang (case finished in %.1f s, dialogs left %s)" % (tag, time.time() - started, left),
                      not left and time.time() < deadline and not any(n.startswith("HUNG") for n in ctx["notes"]))
                check("%s: the process survived" % tag, True)
                if case.startswith("close") or case == "previewclose":
                    try:
                        gone = state["sub"] is None or state["sub"] not in mdi().subWindowList()
                    except RuntimeError:
                        gone = True
                    check("%s: the view was closed during the case" % tag, ctx["closed"] and gone,
                          "" if gone else "its sub-window is still open")
                if ctx["log"] is not None:
                    check("%s: the native print dialog appeared and was answered" % tag,
                          "DIALOG" in log and ("CANCELLED" in log or "PRINTED" in log) and "GONE=True" in log, log)
                if case == "previewclose":
                    check("%s: the open preview repainted its pages after the view closed (%s pages)"
                          % (tag, ctx["pages"]), ctx["repainted"] and (ctx["pages"] or 0) >= 1)
                if case == "previewok":
                    check("%s: the preview showed the view (%s pages)" % (tag, ctx["pages"]), (ctx["pages"] or 0) >= 1)
                if case == "closepdf":
                    check("%s: the export said the view was closed (status %s)" % (tag, messages[-3:]),
                          any("the view was closed" in m or "the 3D view was closed" in m for m in messages))
                if case in ("closeprint_c", "closeprint_p") and view_kind == "3d":
                    check("%s: the print said why it stopped (status %s)" % (tag, messages[-3:]),
                          any("Printing cancelled" in m for m in messages))
                for name in list(FoamApp.listDocuments()):
                    FoamApp.closeDocument(name)
                for sub in list(mdi().subWindowList()):
                    if sub.widget() is not None and sub.widget().metaObject().className() in _EXPECTED.values():
                        sub.close()
                settle(0.5)
    print("BUG4529 PRINT VIEW CLOSE %s: %d pass, %d fail" % (",".join(views), passed, failed), flush=True)
    return failed


if __name__ in ("__main__", "bug4529_print_view_close_gui_check"):
    main()
