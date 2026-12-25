# SPDX-License-Identifier: LGPL-2.1-or-later
# gui_evidence long session: 2700 s -- each crash costs a new FoamCAD window
"""BUG-5047, 5048, 5093, 5094, 5095: the stock (C++) commands whose document or view goes while their dialog is open.

    python Distribution/gui_evidence.py --script Test/bug5047_closed_under_stock_dialog_gui_check.py

closed_under_dialog.py says what a try is and what is expected.
BUG-5048: Save a Copy with a sheet's view in front (closes: nothing) writes the document of the sheet.
BUG-5093: "No" to "Replace hatch?" leaves the hatch. BUG-5094: the dependency graph is exported to PDF; a small program
built here stands in for Graphviz and, as dot does, writes nothing for a format it does not know.
BUG-5095: Save a Copy is off where a text editor or the dependency graph is in front.
The messages of the C++ core count as they can be read in the status bar, and each has its German text.
"""
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from closed_under_dialog import ACTION, PAGE, SHEET, WORK, check, main, run  # noqa: E402

DOT = """
Add-Type -OutputType ConsoleApplication -OutputAssembly '%s' -TypeDefinition @'
using System.Runtime.InteropServices;
class Dot {
    [DllImport("kernel32")] static extern System.IntPtr GetStdHandle(int which);
    [DllImport("kernel32")] static extern bool ReadFile(System.IntPtr file, byte[] to, int size, out int got,
                                                        System.IntPtr none);
    static int Main(string[] args) {
        // not Console.OpenStandardInput: it never returns when it waits on a QProcess pipe before the data comes
        var read = new System.IO.MemoryStream();
        var part = new byte[4096];
        int got;
        while (ReadFile(GetStdHandle(-10), part, part.Length, out got, System.IntPtr.Zero) && got > 0)
            read.Write(part, 0, got);
        byte[] text = null;
        foreach (string arg in args) {
            if (arg.StartsWith("-c")) text = read.ToArray();
            if (arg == "-Tpdf") text = System.Text.Encoding.ASCII.GetBytes("%%PDF-1.4 stand-in");
            if (arg == "-Tsvg") text = System.Text.Encoding.ASCII.GetBytes(
                "<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10'><rect width='5' height='5'/></svg>");
        }
        if (text == null) return 1;
        System.Console.OpenStandardOutput().Write(text, 0, text.Length);
        return 0;
    }
}
'@
"""
(WORK / "dot.ps1").write_text(DOT % (WORK / "dot.exe"), encoding="utf-8")
subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(WORK / "dot.ps1")], check=False)
if (WORK / "dot.exe").is_file():
    shutil.copy(WORK / "dot.exe", WORK / "unflatten.exe")
check("the stand-in for Graphviz is built", (WORK / "dot.exe").is_file())

GRAPH = """
FoamApp.ParamGet("User parameter:BaseApp/Preferences/Paths").SetString("Graphviz", folder)
FoamGui.runCommand("Std_DependencyGraph")
QtTest.QTest.qWait(1500)
sub = area.currentSubWindow()
"""
MACRO = """
macro = os.path.join(folder, "in.FCMacro")
open(macro, "w").write("x = 1\\n")
FoamGui.open(macro)
QtTest.QTest.qWait(400)
sub = area.currentSubWindow()
"""
HATCH = """
view = doc.addObject("TechDraw::DrawViewPart", "View")
view.Source = [doc.Box]
doc.Page.addView(view)
doc.recompute()
QtTest.QTest.qWait(2000)
hatch = doc.addObject("TechDraw::DrawHatch", "Hatch")
hatch.Source, hatch.Label = (view, ["Face0"]), "Old"
doc.recompute()
FoamGui.Selection.clearSelection()
FoamGui.Selection.addSelection(name, "View", "Face0")
"""

FRONT = """
import os
import FoamApp, FoamGui, SpreadsheetGui, TechDrawGui
from PySide6 import QtTest, QtWidgets
folder = %r
area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
FoamGui.Control.closeDialog()
for name in list(FoamApp.listDocuments()):
    FoamApp.closeDocument(name)
doc = FoamApp.newDocument("Front")
doc.addObject("Spreadsheet::Sheet", "Sheet")
template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
template.Template = os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "Templates",
                                 "Default_Template_A4_Landscape.svg")
doc.addObject("TechDraw::DrawPage", "Page").Template = template
doc.recompute()
def note(what):
    QtTest.QTest.qWait(600)
    view = area.currentSubWindow().widget()
    out[what] = [FoamGui.Command.get("Std_SaveCopy").isActive(), view.metaObject().className()]
note("3D view")
FoamGui.ActiveDocument.getObject("Sheet").doubleClicked()
note("sheet")
FoamGui.ActiveDocument.getObject("Page").doubleClicked()
note("page")
""" % str(WORK) + MACRO + 'note("text editor")\nsub.close()\n' + GRAPH + 'note("dependency graph")\nsub.close()\n'

SHEET_LEFT = "Not changed: the sheet was closed or deleted"
VIEW_LEFT = "Export cancelled: the view was closed"
TEXTS = [
    ("Gui::FileDialog",
     "Cancelled: the document was closed or another one became active while the dialog was open"),
    ("Gui::EditorView", "Not saved: the view was closed"),
    ("Gui::EditorView", VIEW_LEFT),
    ("Gui::GraphvizView", VIEW_LEFT),
    ("Gui::GraphvizView", "Not exported: the document was closed"),
    ("Gui::MDIView", VIEW_LEFT),
    ("SpreadsheetGui::SheetView", VIEW_LEFT),
    ("SpreadsheetGui::SheetTableView", SHEET_LEFT),
    ("TechDrawGui::MDIViewPage", VIEW_LEFT),
    ("QObject", SHEET_LEFT),
    ("QObject", "Not imported: the document was closed"),
    ("QObject", "Not exported: the object was closed or deleted"),
    ("QObject", "Not exported: the document was closed"),
    ("QObject", "Not merged: the document was closed"),
    ("QObject", "Not saved: the document was closed"),
    ("QObject", "A print dialog is already open; finish or cancel it first."),
]


def more(tab):
    said = tab.ask(FRONT, 60)
    for what, on, view in (("3D view", True, "Gui::View3DInventor"), ("sheet", True, "SpreadsheetGui::SheetView"),
                           ("page", True, "TechDrawGui::MDIViewPage"), ("text editor", False, "Gui::PythonEditorView"),
                           ("dependency graph", False, "Gui::GraphvizView")):
        seen = said.get(what)
        check("BUG-5095: with a %s in front Save a Copy is %s (%s)" % (what, "on" if on else "off",
                                                                       seen or said.get("error")),
              seen == [on, view])
    said = tab.ask("from PySide6 import QtCore\nfrom Gui import i18n\nwas = i18n.current_language()\n"
                   "i18n.set_language('de')\n"
                   "out['texts'] = [QtCore.QCoreApplication.translate(*pair) for pair in %r]\n"
                   "i18n.set_language(was)\n" % (TEXTS,), 60)
    for (context, text), german in zip(TEXTS, said.get("texts") or [None] * len(TEXTS)):
        check("%s, German: %s -> %s" % (context, text, german or said.get("error")), bool(german) and german != text)


main([
    ("page: Export SVG", "file", "w.svg", PAGE + "\n" + run("TechDraw_ExportPageSVG"), ("view", "document")),
    ("page: Export DXF", "file", "w.dxf", PAGE + ACTION % "Export DXF", ("view", "document")),
    ("page: Export PDF", "file", "w.pdf", PAGE + ACTION % "Export PDF", ("view", "document")),
    ("TechDraw_ExportPageDXF", "file", "w.dxf", PAGE + "\nselect('Page')\n" + run("TechDraw_ExportPageDXF"),
     ("document", "swap")),
    ("TechDraw_Symbol", "file", "r.svg", PAGE + "\nselect('Page')\n" + run("TechDraw_Symbol"), ("document", "other")),
    ("TechDraw_Image", "file", "r.png", PAGE + "\nselect('Page')\n" + run("TechDraw_Image"), ("document", "other")),
    ("TechDraw_PageTemplate", "file", "r.svg", run("TechDraw_PageTemplate"), ("document", "other")),
    ("sheet: export as file", "file", "w.csv",
     "START = lambda: FoamGui.getDocument(name).getObject('Sheet').exportAsFile()\n", ("document", "swap")),
    ("macro editor: Save As", "file", "w.py", MACRO + "START = lambda: FoamGui.SendMsgToActiveView('SaveAs')\n",
     ("view",)),
    ("dependency graph: Save As", "file", "w.gv", GRAPH + "START = lambda: FoamGui.SendMsgToActiveView('SaveAs')\n",
     ("nothing", "view", "document")),
    ("dependency graph: Export PDF", "file", "w.pdf", GRAPH + run("Std_PrintPdf"), ("nothing", "view")),
    ("TechDraw_Hatch, No", "message", "No", HATCH + run("TechDraw_Hatch"), ("nothing",)),
    ("TechDraw_Hatch, Yes", "message", "Yes", HATCH + run("TechDraw_Hatch"), ("nothing", "document")),
    ("Mesh_Import", "file", "r.stl", run("Mesh_Import"), ("document", "other")),
    ("Mesh_Export", "file", "w.stl", "select('Mesh')\n" + run("Mesh_Export"), ("document", "swap")),
    ("Mesh_FillupHoles", "input", None, "select('Mesh')\n" + run("Mesh_FillupHoles"), ("document", "other")),
    ("Part_PointsFromMesh", "input", None, "select('Box')\n" + run("Part_PointsFromMesh"), ("document",)),
    ("Part_Cut of faces", "message", None, "select('FaceA')\nFoamGui.Selection.addSelection(name, 'FaceB')\n"
     + run("Part_Cut"), ("document", "other")),
    ("page chooser of TechDraw_Symbol", "dialog", None, "doc.addObject('TechDraw::DrawPage', 'Page2')\n"
     + run("TechDraw_Symbol"), ("document", "other")),
    ("Spreadsheet_Import", "file", "r.csv", run("Spreadsheet_Import"), ("document", "other")),
    ("Spreadsheet_SetAlias", "dialog", "width", SHEET + "\n" + run("Spreadsheet_SetAlias"), ("document",)),
    ("Spreadsheet_SetAlias, kept", "dialog", "width", SHEET + "\n" + run("Spreadsheet_SetAlias"), ("view",)),
    ("Std_SaveCopy, sheet in front", "file", "w.foamcad", SHEET + "\n" + run("Std_SaveCopy"), ("nothing", "document")),
], more)
