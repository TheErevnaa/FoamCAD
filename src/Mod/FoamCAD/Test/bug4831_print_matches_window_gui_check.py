# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, PLAN-037 guard G2: Print to Scale and Export DXF give the same picture as the window's own PDF.

BUG-4831 (upside down), BUG-4833 (hidden views printed), BUG-4834 (crop windows ignored), BUG-4835 (dimensions without
their lines); second pass BUG-4893 (section, detail and break marks), BUG-4894 (tolerances), BUG-4895 (note and
leader), BUG-4897 (hatch on the whole outline), BUG-4898 (ordinate arrows), BUG-4899 (balloon on a cropped view);
BUG-4923 (hatch of offset and aligned sections); BUG-4896 (radius arrow), BUG-4879 and BUG-4886 (a dimension on a
turned and on a broken view).
One unsymmetrical part (foot, upright with a slanted corner and a hole, rounded end, boss); one sheet per
case, together holding every kind of view, dimension, series and mark. Each sheet is written by DRAWING.EXPORT.PDF
(TechDraw's drawing, as the window shows it), DRAWING.PRINT and DRAWING.EXPORT.DXF. The three files are painted at the
same size and compared: the box round everything drawn, and how much of one picture lies on the other (NEAR mm).
Every page and an overlay (window red, print blue) are saved as pictures in the evidence folder.
Run: Distribution/gui_evidence.py --script Test/bug4831_print_matches_window_gui_check.py --json <out>
"""
import math
import re
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

DOT = 4.0  # picture dots per mm
WIDTH, HEIGHT = 420, 297
AREA = (27, 68, 403, 280)  # the part of the A3 sheet the cases draw in: x0, y0, x1, y1 (clear of the title block)
NEAR = 2.0  # mm
BOX = 3.0  # mm


def housing(Part, V):
    """Front view (X right, Z up): foot 100 x 12, upright 20 x 60 on the left with a slanted corner, R8 right end."""
    c, r = V(92, 0, 4), 8.0
    pts = [V(100, 0, 4), V(100, 0, 0), V(0, 0, 0), V(0, 0, 60), V(12, 0, 60), V(20, 0, 45), V(20, 0, 12), V(92, 0, 12)]
    edges = [Part.makeLine(a, b) for a, b in zip(pts, pts[1:])]
    k = r * 0.5 ** 0.5
    edges.append(Part.Arc(pts[-1], V(c.x + k, 0, c.z + k), pts[0]).toShape())
    body = Part.Face(Part.Wire(edges)).extrude(V(0, 40, 0))
    body = body.cut(Part.makeCylinder(5, 60, V(10, -10, 35), V(0, 1, 0)))
    body = body.cut(Part.makeCylinder(3, 12, V(40, 25, 0)))  # hidden in the front view
    return body.fuse(Part.makeCylinder(9, 15, V(65, 14, 12))).removeSplitter()


def edge(shape, kind, **at):
    """'Part.EdgeN' of the front face (y = 0) by its curve and middle point."""
    for number, e in enumerate(shape.Edges, 1):
        if type(e.Curve).__name__ != kind or abs(e.BoundBox.YMax) > 1e-6:
            continue
        mid = e.CenterOfMass if e.isClosed() else e.valueAt((e.FirstParameter + e.LastParameter) / 2)
        if all(abs(getattr(mid, axis) - value) < 0.2 for axis, value in at.items()):
            return "Housing.Edge%d" % number
    raise RuntimeError("no %s at %s" % (kind, at))


def corner(shape, x, z, y=0.0):
    for number, v in enumerate(shape.Vertexes, 1):
        if abs(v.X - x) + abs(v.Y - y) + abs(v.Z - z) < 1e-6:
            return "Housing.Vertex%d" % number
    raise RuntimeError("no corner at %s, %s" % (x, z))


# ------------------------------------------------------------------ pictures

def _pdf_parts(path):
    """(page size in points, decoded page content, {font name: (bytes per code, code -> text)},
    {picture name: (dots per row, one bit per dot)}, {names of the fully transparent states}) of a one-page PDF."""
    from foamcad.drawing.pdf import _to_unicode
    data = Path(path).read_bytes()
    objects = {int(n): body for n, body in re.findall(rb"(?:^|\s)(\d+) 0 obj(.*?)endobj", data, re.S)}  # last one wins

    def stream(number):
        head, _, raw = objects[number].partition(b"stream")
        raw = raw.lstrip(b"\r\n").rpartition(b"endstream")[0]
        return zlib.decompress(raw) if b"/FlateDecode" in head else raw

    page = next(b for b in objects.values() if re.search(rb"/Type\s*/Page\b(?!s)", b))
    size = [float(v) for v in re.search(rb"/MediaBox\s*\[\s*0 0 ([\d.]+) ([\d.]+)", page).groups()]
    numbers = re.findall(rb"(\d+) 0 R", re.search(rb"/Contents\s*(\[[^\]]*\]|\d+ 0 R)", page).group(1))
    fonts = {}
    for block in re.findall(rb"/Font\s*<<(.*?)>>", data, re.S):
        for name, number in re.findall(rb"/(\S+)\s+(\d+)\s+0\s+R", block):
            body = objects[int(number)]
            table = re.search(rb"/ToUnicode\s+(\d+)", body)
            fonts[name.decode()] = (2 if b"/Type0" in body else 1, _to_unicode(stream(int(table.group(1)))) if table else {})
    images = {}
    for block in re.findall(rb"/XObject\s*<<(.*?)>>", data, re.S):
        for name, number in re.findall(rb"/(\S+)\s+(\d+)\s+0\s+R", block):
            mask = re.search(rb"/Mask (\d+)", objects[int(number)])
            if mask:  # a cut face's hatch: the dots of the mask are its lines
                images[name.decode()] = (int(re.search(rb"/Width (\d+)", objects[int(number)]).group(1)),
                                         stream(int(mask.group(1))))
    unseen = {name.decode() for block in re.findall(rb"/ExtGState\s*<<(.*?)>>", data, re.S)
              for name, number in re.findall(rb"/(\S+)\s+(\d+)\s+0\s+R", block)
              if re.search(rb"/ca 0\s", objects[int(number)])}  # TechDraw's faces: filled, but fully transparent
    return size, b"\n".join(stream(int(n)) for n in numbers), fonts, images, unseen


def pdf_picture(path):
    """A one-page PDF (Qt's or FoamCAD's own writer) painted here: the QtPdf module does not load in FoamCAD.
    Dashed lines are painted solid; letters are painted in Arial at the place and turn the file gives them."""
    from PySide6 import QtCore, QtGui
    size, content, fonts, images, unseen = _pdf_parts(path)
    image = QtGui.QImage(int(WIDTH * DOT), int(HEIGHT * DOT), QtGui.QImage.Format_RGB32)
    image.fill(QtCore.Qt.white)
    painter = QtGui.QPainter(image)
    painter.setTransform(QtGui.QTransform(image.width() / size[0], 0, 0, -image.height() / size[1], 0, image.height()))
    token = re.compile(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>|\[[^\]]*\]|/[^\s/\[<(]+|[^\s/\[<(\]]+")
    path_, clip, args, saved = QtGui.QPainterPath(), None, [], []
    state = {"w": 1.0, "S": (0.0,) * 3, "f": (0.0,) * 3, "font": (1, {}), "size": 1.0, "mode": 0, "seen": True}
    text = QtGui.QTransform()

    def colour(rgb):
        rgb = [float(v) for v in rgb] * (3 if len(rgb) == 1 else 1)
        return QtGui.QColor.fromRgbF(*rgb[:3])

    def letters(string):
        width, table = state["font"]
        if string.startswith(b"<"):
            raw = bytes.fromhex(re.sub(rb"\s", b"", string[1:-1]).decode())
        else:
            raw = re.sub(rb"\\([()\\])", rb"\1", string[1:-1])
            raw = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m.group(1), 8)]), raw)
        if width == 1:
            return raw.decode("cp1252", "replace")
        return "".join(table.get(int.from_bytes(raw[i:i + 2], "big"), "?") for i in range(0, len(raw), 2))

    for word in token.findall(content):
        if word[:1] in b"([</" or re.fullmatch(rb"[-+.\d]+", word):
            args.append(word)
            continue
        op = word.decode()
        n = [float(v) for v in args if re.fullmatch(rb"[-+.\d]+", v)]
        if op == "q":
            painter.save()
            saved.append(dict(state))
        elif op == "Q" and saved:
            painter.restore()
            state = saved.pop()
        elif op == "cm":
            painter.setTransform(QtGui.QTransform(*n), True)
        elif op == "m":
            path_.moveTo(*n)
        elif op == "l":
            path_.lineTo(*n)
        elif op == "c":
            path_.cubicTo(*n)
        elif op == "re":
            path_.addRect(*n)
        elif op == "h":
            path_.closeSubpath()
        elif op in ("W", "W*"):
            clip = QtGui.QPainterPath(path_)
        elif op in ("S", "s", "f", "f*", "B", "B*", "n"):
            if op in ("f", "f*", "B", "B*") and state["seen"]:
                path_.setFillRule(QtCore.Qt.OddEvenFill if "*" in op else QtCore.Qt.WindingFill)
                painter.fillPath(path_, colour(state["f"]))
            if op in ("S", "s", "B", "B*") and state["seen"]:
                pen = QtGui.QPen(colour(state["S"]), 1.5)
                pen.setCosmetic(True)
                painter.strokePath(path_, pen)
            if clip is not None:
                painter.setClipPath(clip, QtCore.Qt.IntersectClip)
            path_, clip = QtGui.QPainterPath(), None
        elif op in ("SCN", "RG", "G") and n:
            state["S"] = n
        elif op in ("scn", "rg", "g") and n:
            state["f"] = n
        elif op == "gs":
            state["seen"] = args[-1][1:].decode() not in unseen
        elif op == "Do" and args[0][1:].decode() in images:
            wide, bits = images[args[0][1:].decode()]
            stamp = QtGui.QImage(bits, wide, len(bits) * 8 // wide, wide // 8, QtGui.QImage.Format_Mono)
            stamp.setColorTable([0x00000000, 0xFF000000])
            painter.save()
            painter.translate(0, 1)
            painter.scale(1.0 / stamp.width(), -1.0 / stamp.height())
            painter.drawImage(0, 0, stamp)
            painter.restore()
        elif op == "BT":
            text = QtGui.QTransform()
        elif op == "Tr":
            state["mode"] = int(n[0])
        elif op == "Tf":
            state["font"], state["size"] = fonts.get(args[0][1:].decode(), (1, {})), n[-1]
        elif op == "Tm":
            text = QtGui.QTransform(*n)
        elif op == "Td":
            text = QtGui.QTransform(1, 0, 0, 1, *n) * text
        elif op == "Tj" and state["mode"] != 3:
            font = QtGui.QFont("Arial")
            font.setPixelSize(100)
            painter.save()
            painter.setTransform(text, True)
            painter.scale(state["size"] / 100.0, -state["size"] / 100.0)
            painter.setFont(font)
            painter.setPen(colour(state["f"]))
            painter.drawText(0, 0, letters(args[-1]))
            painter.restore()
        args = []
    painter.end()
    return image


def dxf_picture(path):
    """The LINE and TEXT entities of a DXF, read tag by tag here (not with the product's reader)."""
    from PySide6 import QtCore, QtGui
    tags = Path(path).read_text(encoding="cp1252").splitlines()
    tags = [(int(a), b) for a, b in zip(tags[::2], tags[1::2])]
    entities, now = [], None
    for code, value in tags:
        if code == 0:
            now = {0: value}
            entities.append(now)
        elif now is not None:
            now[code] = value
    image = QtGui.QImage(int(WIDTH * DOT), int(HEIGHT * DOT), QtGui.QImage.Format_RGB32)
    image.fill(QtCore.Qt.white)
    painter = QtGui.QPainter(image)
    painter.setPen(QtGui.QPen(QtCore.Qt.black, 1.5))

    def at(e, a, b):
        return QtCore.QPointF(float(e[a]) * DOT, (HEIGHT - float(e[b])) * DOT)

    for e in entities:
        if e[0] == "LINE":
            painter.drawLine(at(e, 10, 20), at(e, 11, 21))
        elif e[0] == "TEXT":
            font = QtGui.QFont("Arial")
            font.setPixelSize(max(1, int(float(e[40]) / 0.716 * DOT)))
            painter.save()
            painter.translate(at(e, 10, 20))
            painter.rotate(-float(e.get(50, 0)))
            painter.setFont(font)
            painter.drawText(0, 0, e[1].replace("%%c", "\u2300").replace("%%p", "\u00b1").replace("%%d", "\u00b0"))
            painter.restore()
    painter.end()
    return image


def ink(image):
    """Dark dots of the working area as a numpy mask."""
    import numpy as np
    from PySide6 import QtGui
    grey = image.convertToFormat(QtGui.QImage.Format_Grayscale8)
    data = np.frombuffer(grey.constBits(), np.uint8).reshape(grey.height(), grey.bytesPerLine())[:, :grey.width()]
    mask = data < 160  # the page itself is a light grey
    x0, y0, x1, y1 = AREA
    keep = np.zeros_like(mask)
    keep[int((HEIGHT - y1) * DOT):int((HEIGHT - y0) * DOT), int(x0 * DOT):int(x1 * DOT)] = True
    return mask & keep


def spread(mask, mm):
    """*mask* grown by *mm* on every side (a square brush)."""
    import numpy as np
    n = int(mm * DOT)
    total = np.pad(mask.astype(np.int32), ((n + 1, n), (n + 1, n))).cumsum(0).cumsum(1)
    k = 2 * n + 1
    return (total[k:, k:] - total[:-k, k:] - total[k:, :-k] + total[:-k, :-k]) > 0


def box(mask):
    """(left, bottom, right, top) in sheet mm."""
    import numpy as np
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return None
    return tuple(round(float(v), 1) for v in (xs.min() / DOT, HEIGHT - ys.max() / DOT, xs.max() / DOT,
                                              HEIGHT - ys.min() / DOT))


def compare(window, other):
    """(boxes agree, part of the window's ink that is there, part of the other's ink that belongs there, detail)."""
    a, b = box(window), box(other)
    if a is None or b is None:
        return False, 0.0, 0.0, "window %s, file %s" % (a, b)
    there = float((window & spread(other, NEAR)).sum()) / window.sum()
    belongs = float((other & spread(window, NEAR)).sum()) / other.sum()
    same = all(abs(p - q) <= BOX for p, q in zip(a, b))
    return same, there, belongs, "window box %s, file box %s, shown %.3f, belongs %.3f" % (a, b, there, belongs)


def overlay(window, other, path):
    import numpy as np
    from PySide6 import QtGui
    rgb = np.full(window.shape + (3,), 255, np.uint8)
    rgb[window & ~other] = (230, 0, 0)
    rgb[other & ~window] = (0, 70, 230)
    rgb[window & other] = (60, 60, 60)
    rgb = np.ascontiguousarray(rgb)
    QtGui.QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.shape[1] * 3, QtGui.QImage.Format_RGB888).save(str(path))


# ------------------------------------------------------------------ the sheets

def scenario(live, lane):
    mm = live.mm

    def do(op, **params):
        ok, reply = live.ex(op, **params)
        if not ok:
            lane.check(False, "%s %s commits" % (op, params.get("name", "")), reply)
        return ok

    def sheet(name):
        do("DRAWING.NEW_SHEET", name=name)

    def base(name, sheet_name, x=130, y=170, **more):
        do("DRAWING.VIEW.BASE", name=name, sheet=sheet_name, direction=more.pop("direction", "front"), scale=1.0,
           x=mm(x), y=mm(y), **(more or {"source": ["Housing"]}))

    def dim(name, view, kind, first, x, y, **more):
        do("DRAWING.DIMENSION", name=name, view=view, kind=kind, edge=first, x=mm(x), y=mm(y), **more)

    live.feature("Housing", housing)
    shape = live.gui(lambda doc: doc.Housing.Shape.copy())
    slant, wall = edge(shape, "Line", x=16, z=52.5), edge(shape, "Line", x=0, z=30)
    foot, hole = edge(shape, "Line", x=50, z=0), edge(shape, "Circle", x=10, z=35)
    round_end = edge(shape, "Circle", x=92 + 8 * 0.5 ** 0.5)
    a, b, c, d = corner(shape, 0, 0), corner(shape, 100, 0), corner(shape, 20, 45), corner(shape, 12, 60)

    # the front view's centre is the middle of the part's box: model (50, 30) at the view's x, y
    sheet("Views")
    base("Front", "Views", 250, 180, source=["Housing"], hidden_lines=True)
    do("DRAWING.VIEW.PROJECTED", name="Side", base="Front", direction="right", gap=mm(30))
    do("DRAWING.VIEW.PROJECTED", name="Plan", base="Front", direction="top", gap=mm(15))

    sheet("Sections")
    base("SBase", "Sections", 90, 180, direction="top", source=["Housing"])
    do("DRAWING.VIEW.SECTION", name="Cut", base="SBase", axis="y", side="-", offset=mm(20), gap=mm(20))

    sheet("Stepped")
    base("TBase", "Stepped", 100, 180, direction="top", source=["Housing"])
    do("DRAWING.VIEW.SECTION", name="Steps", base="TBase", kind="offset", side="-", gap=mm(20),
       points=[[mm(-5), mm(25), mm(0)], [mm(52), mm(25), mm(0)], [mm(52), mm(14), mm(0)], [mm(105), mm(14), mm(0)]])

    sheet("Bent")
    base("EBase", "Bent", 100, 180, direction="top", source=["Housing"])
    do("DRAWING.VIEW.SECTION", name="Bend", base="EBase", kind="aligned", side="-", gap=mm(20),
       points=[[mm(-5), mm(20), mm(0)], [mm(50), mm(20), mm(0)], [mm(110), mm(35), mm(0)]])

    sheet("Turned")
    base("UBase", "Turned", 110, 180, direction="top", source=["Housing"])

    def turn(doc):
        doc.UBase.Rotation = 30
        doc.recompute()
    live.gui(turn)
    dim("UDim", "UBase", "length", foot, 127, 150)
    do("DRAWING.VIEW.SECTION", name="Turn", base="UBase", axis="y", side="-", offset=mm(20), gap=mm(20))

    sheet("Details")
    base("DBase", "Details", 110, 170)
    do("DRAWING.VIEW.DETAIL", name="Zoom", base="DBase", at=[mm(14), mm(0), mm(50)], radius=mm(14), magnification=2.0,
       x=mm(290), y=mm(190))

    sheet("Breaks")
    base("BBase", "Breaks", 200, 180)
    dim("BDim", "BBase", "length", foot, 200, 130)
    do("DRAWING.VIEW.BROKEN", name="Short", base="BBase", axis="horizontal", start=mm(25), end=mm(50), gap=mm(8))
    dim("BDim2", "Short", "length", foot, 200, 130)

    sheet("Crops")
    base("CBase", "Crops", 110, 170)
    do("DRAWING.VIEW.CROP", name="Win", views=["CBase"], width=mm(60), height=mm(40), x=mm(230), y=mm(190))

    sheet("Lengths")
    base("LBase", "Lengths", 200, 180)
    dim("DLen", "LBase", "length", foot, 215, 128)
    dim("DSlant", "LBase", "length", slant, 188, 214)
    dim("DHor", "LBase", "horizontal", a, 160, 138, edge2=c)
    dim("DVer", "LBase", "vertical", a, 135, 185, edge2=d)
    dim("DDist", "LBase", "distance", c, 220, 190, edge2=b)

    sheet("Rounds")
    base("RBase", "Rounds", 200, 180)
    dim("DDia", "RBase", "diameter", hole, 130, 205)
    dim("DRad", "RBase", "radius", round_end, 268, 180)
    dim("DAng", "RBase", "angle", wall, 163, 180, edge2=slant)
    dim("DTol", "RBase", "length", foot, 200, 130, tol_plus=mm(0.2), tol_minus=mm(0.1))
    dim("DTolE", "RBase", "vertical", a, 110, 165, edge2=d, tol_plus=mm(0.1), tol_minus=mm(0.1))

    for name, mode in (("Chain", "chain"), ("Stack", "baseline"), ("Ordinate", "ordinate")):
        sheet(name)
        base(name + "View", name, 200, 180)
        do("DRAWING.DIMENSION.SERIES", name=name + "S", view=name + "View", axis="horizontal", mode=mode,
           points=[a, corner(shape, 20, 12), b])
    heads = live.gui(lambda doc: {o.Name: str(o.ViewObject.ArrowStyle) for o in doc.Objects
                                  if getattr(o, "FcSeries", "") == "ordinate"})
    lane.check(bool(heads) and set(heads.values()) == {"None"}, "Ordinate: no arrowheads in the window", heads)

    sheet("Marks")
    base("MBase", "Marks", 160, 180)
    do("DRAWING.HATCH", action="add", view="MBase", face="Face0", pattern="diagonal", name="Fill")
    do("DRAWING.ANNOTATE", kind="note", view="MBase", text="NOTE A", edge=hole, x=mm(60), y=mm(215), name="Note")
    do("DRAWING.ANNOTATE", kind="surface_finish", view="MBase", text="3.2", edge=foot, x=mm(200), y=mm(110),
       name="Finish")

    do("CAD.ASSEMBLY.CREATE", name="Asm")
    do("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Housing", name="One")
    sheet("Parts")
    base("PBase", "Parts", 110, 180, assembly="Asm")
    do("DRAWING.BOM", name="List", sheet="Parts", assembly="Asm", x=mm(300), y=mm(240))
    do("DRAWING.VIEW.CROP", name="PWin", views=["PBase"], width=mm(60), height=mm(40), x=mm(200), y=mm(170))
    do("DRAWING.BALLOON", name="Ball", view="PBase", bom="List", item=1)

    def bubble(doc):  # its place on the sheet: the crop window shows the view's origin at its own middle
        ball, view, win = doc.Ball, doc.PBase, doc.PWin
        return [float(getattr(win, k)) + float(getattr(view, k)) + float(getattr(ball, k)) * view.Scale for k in "XY"]
    x, y = live.gui(bubble)
    lane.check(174 <= x <= 226 and 154 <= y <= 186, "Parts: the balloon lies inside the crop window", (x, y))
    gap = live.gui(lambda doc: math.hypot(float(doc.Ball.X) - float(doc.Ball.OriginX),
                                          float(doc.Ball.Y) - float(doc.Ball.OriginY)) * doc.PBase.Scale)
    lane.check(gap > 8.0, "Parts: the balloon stands clear of the point it names", gap)

    # the wrong views stay out: one more sheet whose dimensioned view was switched off by the user
    sheet("Hidden")
    base("HShown", "Hidden", 100, 180)
    base("HOff", "Hidden", 280, 180)
    dim("HDim", "HOff", "length", foot, 280, 130)
    live.gui(lambda doc: [setattr(doc.getObject(n).ViewObject, "Visibility", False) for n in ("HOff", "HDim")])

    out = live.folder
    for name in ("Views", "Sections", "Stepped", "Bent", "Turned", "Details", "Breaks", "Crops", "Lengths",
                 "Rounds", "Chain", "Stack", "Ordinate", "Marks", "Parts", "Hidden"):
        files = {"window": out / (name + "-window.pdf"), "print": out / (name + "-print.pdf"),
                 "dxf": out / (name + ".dxf")}
        if not (do("DRAWING.EXPORT.PDF", sheet=name, path=str(files["window"]))
                and do("DRAWING.PRINT", sheet=name, path=str(files["print"]), scale="1:1")
                and do("DRAWING.EXPORT.DXF", sheet=name, path=str(files["dxf"]))):
            continue

        def look(name=name, files=files):
            shown = {}
            for key, path in files.items():
                picture = dxf_picture(path) if key == "dxf" else pdf_picture(path)
                picture.save(str(out / ("%s-%s.png" % (name, key))))
                shown[key] = ink(picture)
            overlay(shown["window"], shown["print"], out / (name + "-overlay.png"))
            return {key: compare(shown["window"], shown[key]) for key in ("print", "dxf")}

        for key, (same, there, belongs, detail) in L.on_gui(look).items():
            lane.check(same and there > 0.97 and belongs > 0.97, "%s: %s shows what the window shows" % (name, key),
                       detail)


L.run(scenario, "bug4831_print_matches_window_gui_check", timeout=900)
