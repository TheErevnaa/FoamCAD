# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, PLAN-037: BUG-4859, BUG-4870 and BUG-4796 on the drawing exports.

4859: an assembly configuration hides a part and the sheet (base view, section, detail) is exported at once. The file must
hold the finished views of that configuration. An export keeps no model change, so where its own refresh restarts views it
refuses and names Refresh; after a Refresh the export made at once must be the same as one made after everything settled.
4870: a note whose hole is gone is flagged; Export PDF and Export DXF must say so, as Export SVG and Print to Scale do.
4796: Print to Scale's panel starts at 1:1 and the operation prints 1:1 when no scale is given, on any paper; a series
along the vertical axis lies left of the part when no side is given, as the panel's "-" does.
Run: Distribution/gui_evidence.py --script Test/bug4859_export_checks_gui_check.py --json <out>
"""
import json
import re
import sys
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def plate(Part, V):
    """A 200 x 100 plate with 200 holes: its hidden lines take a moment."""
    body = Part.makeBox(200, 100, 10)
    holes = [Part.makeCylinder(2.5, 10, V(8 + 9.6 * i, 8 + 9.3 * j, 0)) for i in range(20) for j in range(10)]
    return body.cut(Part.makeCompound(holes))


def drawn(path):
    """How many path pieces the PDF's page draws."""
    data, count = Path(path).read_bytes(), 0
    for raw in re.findall(rb"stream\r?\n(.*?)endstream", data, re.S):
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            pass
        count += len(re.findall(rb"[\d.]\s+[lc]\s", raw))
    return count


def scenario(live, lane):
    mm, out = live.mm, live.folder

    def do(op, **params):
        ok, reply = live.ex(op, **params)
        if not ok:
            lane.check(False, "%s %s commits" % (op, params.get("name", "")), str(reply)[:900])
        return ok, reply

    def busy():
        from Gui.drawing_ready import views_busy
        return live.gui(views_busy)

    def settle():
        end = time.monotonic() + 90
        while time.monotonic() < end:
            if not busy():
                time.sleep(1.0)
                if not busy():
                    return
            time.sleep(0.2)
        raise RuntimeError("the views never settled")

    # ---- 4859
    live.feature("Plate", plate)
    do("CAD.ASSEMBLY.CREATE", name="Asm")
    do("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Plate", name="One")
    do("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Plate", name="Two")
    do("CAD.ASSEMBLY.CONFIG.SAVE", assembly="Asm", name="Both")

    def lift(doc):
        import FoamApp
        doc.Two.Placement = FoamApp.Placement(FoamApp.Vector(0, 60, 40), FoamApp.Rotation())
        doc.recompute()
    live.gui(lift)
    do("DRAWING.NEW_SHEET", name="Sheet")
    do("DRAWING.VIEW.BASE", name="Top", sheet="Sheet", assembly="Asm", direction="top", scale=0.5, x=mm(100), y=mm(200))
    do("DRAWING.VIEW.SECTION", name="Cut", base="Top", axis="y", side="-", offset=mm(17), gap=mm(20))
    do("DRAWING.VIEW.DETAIL", name="Zoom", base="Top", at=[mm(27), mm(26), mm(10)], radius=mm(15), magnification=2.0,
       x=mm(290), y=mm(200))
    settle()

    def configure(hidden):
        """Activate a configuration that hides *hidden*; storing one never recomputes the document (assembly_configs)."""
        def change(doc):
            from foamcad.cad import assembly_configs as C
            asm = doc.Asm
            data = C.stored(asm)
            C._find(data, "Both")["hidden"] = list(hidden)
            data["active"] = "Both"
            C._write(asm, data)
        live.gui(change)

    def export_twice(op, label, hidden):
        configure(hidden)
        first, second = out / (label + "-now.pdf"), out / (label + "-later.pdf")
        ok, reply = live.ex(op, sheet="Sheet", path=str(first))
        lane.check(not ok and "DRAWING.REFRESH" in str(reply) and not first.exists(),
                   "%s: refused while its views are out of date, naming Refresh" % label, str(reply)[:600])
        do("DRAWING.REFRESH", sheet="Sheet")
        do(op, sheet="Sheet", path=str(first), overwrite=True)
        settle()
        do(op, sheet="Sheet", path=str(second))
        a, b = drawn(first), drawn(second)
        lane.check(a == b, "%s: the file made at once after Refresh holds the finished views" % label,
                   "%d pieces at once, %d later" % (a, b))
        return b

    for op, label in (("DRAWING.EXPORT.PDF", "pdf"), ("DRAWING.PRINT", "print")):
        one, two = export_twice(op, label + " hide", ["Two"]), export_twice(op, label + " show", [])
        lane.check(one < 0.8 * two, "%s: the hidden part is left out" % label, "%d pieces without it, %d with" % (one, two))

    # the user's own way: hide a part, save that as a configuration, apply the other, export at once
    do("CAD.ASSEMBLY.CONFIG.SAVE", assembly="Asm", name="Solo")
    configure(["Two"])
    do("DRAWING.REFRESH", sheet="Sheet")
    do("CAD.ASSEMBLY.CONFIG.APPLY", assembly="Asm", name="Solo")
    # BUG-4900: applying it redraws the assembly's views, so the export made at once holds both parts
    ok, reply = live.ex("DRAWING.PRINT", sheet="Sheet", path=str(out / "applied.pdf"))
    pieces = drawn(out / "applied.pdf") if ok else reply
    lane.check(pieces == two, "4900: Print at once after Apply Configuration shows both parts", "%s, %s expected"
               % (str(pieces)[:500], two))
    settle()

    def picture(doc):
        """Highest and lowest point of the window's own section picture."""
        ys = [y for e in doc.Cut.getVisibleEdges(True) for y in (e.BoundBox.YMin, e.BoundBox.YMax)]
        return round(max(ys) - min(ys), 2)
    before = live.gui(picture)
    do("CAD.ASSEMBLY.EXPLODE", assembly="Asm", name="Apart", moves=[{"object": "Two", "offset": [mm(0), mm(0), mm(60)]}])
    do("CAD.ASSEMBLY.CONFIG.APPLY", assembly="Asm", name="Apart")
    settle()
    apart = live.gui(picture)
    lane.check(abs(apart - before - 30.0) < 0.1, "4900: the section follows a part an exploded configuration moves",
               "%s mm high before, %s after (scale 0.5, moved 60 mm)" % (before, apart))
    do("CAD.ASSEMBLY.CONFIG.APPLY", assembly="Asm")
    settle()
    lane.check(live.gui(picture) == before, "4900: and comes back with the assembled state", live.gui(picture))

    # ---- 4870
    def block(Part, V, hole=True):
        body = Part.makeBox(60, 30, 40)
        return body.cut(Part.makeCylinder(5, 30, V(20, 0, 20), V(0, 1, 0))) if hole else body

    live.feature("Block", block)
    hole = live.gui(lambda doc: next("Block.Edge%d" % i for i, e in enumerate(doc.Block.Shape.Edges, 1)
                                     if type(e.Curve).__name__ == "Circle" and abs(e.BoundBox.YMax) < 1e-6))
    corners = live.gui(lambda doc: ["Block.Vertex%d" % i for z in (0, 40) for i, v in enumerate(doc.Block.Shape.Vertexes, 1)
                                    if abs(v.X) + abs(v.Y) + abs(v.Z - z) < 1e-6])
    do("DRAWING.NEW_SHEET", name="Marked")
    do("DRAWING.VIEW.BASE", name="Front", sheet="Marked", source=["Block"], direction="front", scale=1.0, x=mm(150),
       y=mm(180))
    settle()
    # ---- 4796, the series' side
    for name, more in (("Free", {}), ("Left", {"side": "-"})):
        do("DRAWING.DIMENSION.SERIES", name=name, view="Front", axis="vertical", mode="chain", points=corners, **more)
    where = live.gui(lambda doc: [round(float(doc.getObject(n + "1").X), 3) for n in ("Free", "Left")])
    lane.check(where[0] == where[1] < 0, "4796: a vertical series with no side lies left of the part, as side '-'", where)

    do("DRAWING.ANNOTATE", kind="note", view="Front", text="BORE", edge=hole, x=mm(60), y=mm(235), name="Note")

    def lose(doc):
        import Part
        import FoamApp
        doc.Block.Shape = block(Part, FoamApp.Vector, hole=False)
        doc.recompute()
    live.gui(lose)
    settle()
    for op, ext in (("DRAWING.EXPORT.SVG", "svg"), ("DRAWING.PRINT", "print.pdf"), ("DRAWING.EXPORT.PDF", "pdf"),
                    ("DRAWING.EXPORT.DXF", "dxf")):
        _ok, reply = do(op, sheet="Marked", path=str(out / ("marked." + ext)))
        said = [w for w in reply.get("warnings", []) if "annotation Note" in str(w)]
        lane.check(bool(said), "4870: %s names the flagged note" % op, said or reply.get("warnings"))

    # ---- 4796, the print scale
    _ok, reply = do("DRAWING.PRINT", sheet="Marked", path=str(out / "plain.pdf"))
    lane.check('"print_scale": 1.0' in json.dumps(reply), "4796: the operation prints 1:1 with no scale", "")
    ok, reply = live.ex("DRAWING.PRINT", sheet="Marked", path=str(out / "a4.pdf"), paper="A4")
    lane.check(not ok and "choose 'fit'" in str(reply), "4796: on A4 it is 1:1 too, refused because it does not fit",
               str(reply)[:500])
    live.gui(lambda doc: doc.Marked.ViewObject.doubleClicked())
    time.sleep(1)
    reply = live.open_tool("FoamCAD_DrawingPrint")
    field = live.field("scale")
    live.shot("print-panel")
    lane.check(field is not None and "1:1" in str(field), "4796: the panel starts at 1:1", field or str(reply)[:500])
    live.keys("Escape")


L.run(scenario, "bug4859_export_checks_gui_check", timeout=900)
