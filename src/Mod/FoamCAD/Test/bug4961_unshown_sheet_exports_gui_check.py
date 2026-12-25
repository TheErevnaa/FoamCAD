# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4961: a sheet that was never shown exports and prints the same as once it has been shown.

FoamCADCmd makes a drawing of two sheets and exports them itself (no window). The file is opened here and its sheets are
exported by every route before one of them is shown, then shown and exported again: Export PDF (also by an agent), Export
SVG, Print to Scale, Export DXF, the stock PDF export (page menu, Print Active View) and the picture Print All Pages
paints. The same number of lines and texts is wanted each time, the title block included; so too after the file is
saved here and opened again, and for a sheet made here and never shown. The drawing template's own file is gone when the
drawing is opened, as on another computer: the sheet carries a copy of it.
Run: Distribution/gui_evidence.py --script Test/bug4961_unshown_sheet_exports_gui_check.py --json <out>
"""
import os
import re
import subprocess
import sys
import zlib
from pathlib import Path

TEST = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST))
import p24_live as L  # noqa: E402

SHEETS = ("Full", "Second")
ROUTES = (("EXPORT.PDF", ".pdf"), ("EXPORT.SVG", ".svg"), ("PRINT", "-print.pdf"), ("EXPORT.DXF", ".dxf"))
MAKER = r'''
import os, shutil, sys, FoamApp, Part
sys.modules["__main__"].App = FoamApp
from uuid import uuid4
from foamcad.agent.discovery import register_families
from foamcad.cad.units import Quantity
from foamcad.capability import CapabilityRegistry
from foamcad.facade import Actor, Command, Facade, Source
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable
folder = os.environ["BUG4961_FOLDER"]
V, mm = FoamApp.Vector, lambda v: Quantity(float(v), "mm")
doc = FoamApp.newDocument("Unshown")
f = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
register_families(f)
def do(op, **p):
    r = f.execute(Command(op, Actor.USER, Source.API, f.head, uuid4().hex, p))
    print("MAKER", op, p.get("name", p.get("sheet")), r.succeeded, "" if r.succeeded else r.message)
doc.addObject("Part::Feature", "Block").Shape = Part.makeBox(100, 40, 30).cut(
    Part.makeCylinder(5, 60, V(25, -10, 15), V(0, 1, 0)))
doc.recompute()
edges = list(enumerate(doc.Block.Shape.Edges, 1))
hole = "Block.Edge%d" % next(i for i, e in edges if type(e.Curve).__name__ == "Circle" and abs(e.Curve.Center.y) < 1e-6)
def corner(x):
    return "Block.Vertex%d" % next(i for i, v in enumerate(doc.Block.Shape.Vertexes, 1) if (v.Point - V(x, 0, 0)).Length < 1e-6)
do("DRAWING.NEW_SHEET", name="Full")
do("DRAWING.VIEW.BASE", name="Front", sheet="Full", direction="front", source=["Block"], scale=1.0, x=mm(130), y=mm(200))
do("DRAWING.VIEW.PROJECTED", name="Beside", base="Front", direction="right")
do("DRAWING.VIEW.DETAIL", name="Zoom", base="Front", at=[mm(25), mm(0), mm(15)], radius=mm(12), magnification=2.0, x=mm(330), y=mm(120))
do("DRAWING.HATCH", action="add", view="Front", face="Face0", pattern="diagonal", name="Fill")
do("DRAWING.ANNOTATE", kind="note", view="Front", text="NOTE A", edge=hole, x=mm(60), y=mm(250), name="Note")
do("DRAWING.DIMENSION.SERIES", name="Ord", view="Front", axis="horizontal", mode="chain", points=[corner(0), corner(100)])
do("DRAWING.NEW_SHEET", name="Second", template="A4_Landscape_titleblock")
do("DRAWING.VIEW.BASE", name="Top", sheet="Second", direction="top", source=["Block"], scale=1.0, x=mm(150), y=mm(130))
for name in ("Full", "Second"):  # the template file is one of this folder, and not there any more afterwards
    template = doc.getObject(name).Template
    own = os.path.join(folder, name + "-template.svg")
    fields = dict(template.EditableTexts)
    shutil.copy(template.Template, own)
    template.Template = own
    template.EditableTexts = fields
doc.recompute()
def export(kind):
    for name in ("Full", "Second"):
        for op, end in (("EXPORT.PDF", ".pdf"), ("EXPORT.SVG", ".svg"), ("PRINT", "-print.pdf"), ("EXPORT.DXF", ".dxf")):
            do("DRAWING." + op, sheet=name, path=os.path.join(folder, name + "-" + kind + end))
export("template there")
doc.saveAs(os.path.join(folder, "Unshown.FCStd"))
for name in ("Full", "Second"):
    os.remove(os.path.join(folder, name + "-template.svg"))
export("no window")
print("MAKER done", flush=True)
'''


def amount(path):
    """What a file draws: line pieces and texts."""
    data = Path(path).read_bytes()
    if path.suffix == ".pdf":
        pieces = texts = 0
        for raw in re.findall(rb"stream\r?\n(.*?)endstream", data, re.S):
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                pass
            pieces += len(re.findall(rb"[\d.]\s+(?:[lc]|re)\s", raw))
            texts += len(re.findall(rb"[>)\]]\s*T[jJ]\s", raw))
        return pieces, texts
    if path.suffix == ".svg":
        return len(re.findall(rb"<(?:path|polyline|line|rect)\b", data)), len(re.findall(rb"<text\b", data))
    return len(re.findall(rb"\n\s*LINE\r?\n", data)), len(re.findall(rb"\n\s*TEXT\r?\n", data))


def scenario(live, lane):
    import FoamApp
    import FoamGui
    from PySide6 import QtTest

    folder = live.folder
    script = folder / "maker.py"
    script.write_text(MAKER, encoding="utf-8")
    run = subprocess.run([str(Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"), str(script)], capture_output=True,
                         text=True, stdin=subprocess.DEVNULL, env=dict(os.environ, BUG4961_FOLDER=str(folder)))
    said = [line for line in (run.stdout + run.stderr).splitlines() if "MAKER" in line or "rror" in line]
    if not lane.check(any("MAKER done" in s for s in said) and not any(" False " in s for s in said),
                      "FoamCADCmd made the drawing", "\n".join(said)[-900:]):
        return

    path = str(folder / "Unshown.FCStd")

    def export(kind, names):
        """What every route of this window writes for the sheets *names*."""
        import TechDrawGui
        from PySide6 import QtCore, QtGui
        from Gui.commands import invoke
        from job_wait import resolve
        doc, files = FoamApp.getDocument("Unshown"), {}
        for name in names:
            for op, end in ROUTES:
                file = folder / (name + "-" + kind + end)
                result = resolve(invoke("DRAWING." + op, sheet=name, path=str(file)))
                if not result.succeeded:
                    lane.check(False, "%s: %s %s" % (kind, op, name), result.message)
                files[name, op] = amount(file) if file.exists() else None
            file = folder / (name + "-" + kind + "-stock.pdf")
            TechDrawGui.exportPageAsPdf(doc.getObject(name), str(file))
            files[name, "stock PDF"] = amount(file)
            # Print All Pages asks for a printer first; what it then does is paint the sheet's scene (PagePrinter::renderPage)
            size = doc.getObject(name).Template
            page = QtCore.QRectF(0, -10 * size.Height.Value, 10 * size.Width.Value, 10 * size.Height.Value)
            image = QtGui.QImage(int(page.width() / 4), int(page.height() / 4), QtGui.QImage.Format_Grayscale8)
            image.fill(255)
            painter = QtGui.QPainter(image)
            TechDrawGui.getSceneForPage(doc.getObject(name)).render(painter, QtCore.QRectF(image.rect()), page)
            painter.end()
            image.save(str(folder / (name + "-" + kind + "-scene.png")))
            files[name, "Print All"] = sum(  # without the unset bytes that fill up a row
                v < 128 for y in range(image.height()) for v in bytes(image.constScanLine(y))[:image.width()])
        return files

    def state():
        doc = FoamApp.getDocument("Unshown")
        return FoamGui.getDocument(doc.Name).Modified, doc.UndoCount, [
            o.Name for o in doc.Objects if o.TypeId == "TechDraw::DrawPage" and o.ViewObject.Visibility]

    def show(names):
        for name in names:
            FoamApp.getDocument("Unshown").getObject(name).ViewObject.doubleClicked()
            QtTest.QTest.qWait(1000)

    def compare(before, after, kind):
        for key in after:
            lane.check(before[key] == after[key] and after[key], "%s %s: %s as shown" % (*key, kind),
                       "%s before, %s after (lines, texts)" % (before[key], after[key]))

    # opened and exported by an agent first
    opened, err = live.c.tool("document_open", path=path, pid=os.getpid())
    lane.check(not err, "the file opens", opened if err else "")
    live.c.tool("session_detach")
    live.c.tool("session_attach", session_id=opened["session_id"])
    L.on_gui(lambda: QtTest.QTest.qWait(2500))
    seen = L.on_gui(state)
    lane.check(seen == (False, 0, []), "opening changed nothing and showed no sheet", seen)
    agent = {}
    for name in SHEETS:
        ok, reply = live.ex("DRAWING.EXPORT.PDF", sheet=name, path=str(folder / (name + "-agent.pdf")))
        agent[name, "EXPORT.PDF"] = amount(folder / (name + "-agent.pdf")) if ok else str(reply)[:500]
    before = L.on_gui(lambda: export("never shown", SHEETS), timeout=300)
    L.on_gui(lambda: show(SHEETS))
    after = L.on_gui(lambda: export("shown", SHEETS), timeout=300)
    compare(before, after, "never shown")
    for key, value in agent.items():
        lane.check(value == after[key], "%s %s by an agent, never shown: as shown" % key, "%s, %s" % (value, after[key]))

    # a sheet made in the window and not shown, saved with it, and the sheets closed before
    live.ex("DRAWING.NEW_SHEET", name="New")
    ok, reply = live.ex("DRAWING.VIEW.BASE", name="Third", sheet="New", direction="front", source=["Block"], scale=1.0,
                        x=live.mm(130), y=live.mm(200))
    lane.check(ok, "a new sheet is made in the window", "" if ok else str(reply)[:500])
    live.c.tool("session_detach")

    def again():
        QtTest.QTest.qWait(1500)
        doc = FoamApp.getDocument("Unshown")
        for o in doc.Objects:
            if o.TypeId == "TechDraw::DrawPage":
                o.ViewObject.hide()
        new = export("made here", ("New",))
        doc.save()
        FoamApp.closeDocument("Unshown")
        FoamApp.openDocument(path)
        QtTest.QTest.qWait(2500)
        lane.check(state() == (False, 0, []), "opening it again changed nothing and showed no sheet", state())
        unseen = export("again", (*SHEETS, "New"))
        show(("New",))
        new_shown = export("shown", ("New",))
        FoamApp.closeDocument("Unshown")
        return new, unseen, new_shown

    new, unseen, new_shown = L.on_gui(again, timeout=300)
    compare(new, new_shown, "made here, never shown")
    compare(unseen, {**after, **new_shown}, "saved and opened again, not shown")

    for name in SHEETS:
        for op, end in ROUTES:
            there, gone = (amount(folder / (name + "-" + k + end)) for k in ("template there", "no window"))
            lane.check(there == gone and there[1] > 9, "%s %s without a window: the title block without its own file" % (name, op),
                       "%s with the file, %s without (lines, texts)" % (there, gone))


L.run(scenario, "bug4961_unshown_sheet_exports_gui_check", timeout=600)
