# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-5-1: a feature keeps the face or edge it was given when an edit of the body changes its name or number.

A corner cut off the top of a block makes the top lose its name ("?Face6") and gives the other faces and edges new
numbers. Surface features then took the face that has the old number, PartDesign's Draft left the draft out, and fillets
that keep their edges as numbers rounded another edge, all up to date and without a message. Checked against the same
feature made new after the edit; where that is refused, the kept one must not be up to date on another face. Also
Undo, Redo, a file opened again and one saved without any record of the faces, a face cut in two (all its pieces, as
Shell does), a face that is gone, and a file that was saved after the feature had jumped.

Run:  foamcadcmd Test/p38_lost_face_native_check.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import V, check, close, deg, finish, mm  # noqa: E402
from p38_env import Opened, Session, flat, section, stale  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

FAR = V(200, 0, 0)
GONE = "Pick the face again"


def notch(size, at, height=20):
    def edit(doc):
        doc.Notch.Length, doc.Notch.Width, doc.Notch.Height = size
        doc.Notch.Placement.Base = V(*at)
        doc.Block.Height = height
    return edit


CORNER = notch((35, 15, 20), (-5, -5, 10))
HOLED = notch((10, 10, 60), (20, 15, -20))
EDITS = {"a corner cut off": (CORNER, 20), "a corner cut off and 10 higher": (notch((35, 15, 20), (-5, -5, 20), 30), 30),
         "cut in two": (notch((10, 60, 20), (25, -5, 10)), 20),
         "a hole through it": (HOLED, 20)}
ALL_GONE = notch((80, 60, 20), (-5, -5, 10))


def model(edit=None):
    env = Session("LostFace")
    doc = env.doc
    block, tool = doc.addObject("Part::Box", "Block"), doc.addObject("Part::Box", "Notch")
    block.Length, block.Width, block.Height = 60, 40, 20
    notch((35, 15, 20), FAR)(doc)
    cut = doc.addObject("Part::Cut", "Body")
    cut.Base, cut.Tool = block, tool
    knife = doc.addObject("Part::Feature", "Knife")  # a plane across x 20
    knife.Shape = Part.Face(Part.makePolygon([V(20, -50, -50), V(20, 100, -50), V(20, 100, 100), V(20, -50, 100), V(20, -50, -50)]))
    doc.addObject("Part::Feature", "Beside").Shape = Part.makePlane(60, 30, V(0, 41, 20))
    if edit is not None:
        edit(doc)
    doc.recompute()
    return env


def top(doc, height):
    return ["Body.Face%d" % i for i, f in enumerate(doc.Body.Shape.Faces, 1)
            if abs(f.CenterOfMass.z - height) < 1e-6 and f.BoundBox.ZLength < 1e-6]


def one(refs):
    return refs[0] if len(refs) == 1 else refs


#: name: refs of the top -> (command, parameters)
SURFACES = {
    "Offset": lambda r: ("CAD.SURFACE.OFFSET", dict(source=one(r), distance=mm(3))),
    "Thicken": lambda r: ("CAD.SURFACE.THICKEN", dict(source=one(r), thickness=mm(2))),
    "To NURBS": lambda r: ("CAD.SURFACE.TO_NURBS", dict(source=one(r))),
    "Orient": lambda r: ("CAD.SURFACE.ORIENT", dict(source=one(r), action="flip")),
    "Untrim": lambda r: ("CAD.SURFACE.UNTRIM", dict(source=one(r), mode="all")),
    "Trim": lambda r: ("CAD.SURFACE.TRIM", dict(target=one(r), tool="Knife", keep=[[mm(55), mm(30), mm(20)]])),
    "Sew": lambda r: ("CAD.SURFACE.SEW", dict(sources=[*r, "Beside"], tolerance=mm(1.5), solid=False, heal=False)),
    "Deform": lambda r: ("CAD.SURFACE.DEFORM", dict(source=r, mode="twist", angle=deg(20), length=mm(60))),
    "Flatten": lambda r: ("CAD.SURFACE.FLATTEN", dict(source=one(r))),
    "Offset with a distance of its own": lambda r: (
        "CAD.SURFACE.OFFSET", dict(source="Body", distance=mm(3), face_distances={ref: mm(5) for ref in r})),
}


def make(env, command, params):
    before = {o.Name for o in env.doc.Objects}
    result = env.run(command, quiet=True, **params)
    env.doc.recompute()
    if not result.succeeded:
        return None, result.message
    return [o.Name for o in env.doc.Objects if o.Name not in before and o.isDerivedFrom("Part::Feature")][-1], ""


def measure(obj):
    shape = obj.Shape
    centre = sum((f.CenterOfMass * f.Area for f in shape.Faces), V()) / shape.Area
    box = shape.BoundBox
    return (shape.Area, sum(s.Volume for s in shape.Solids), len(shape.Faces), *centre,
            box.XMin, box.XMax, box.YMin, box.YMax, box.ZMin, box.ZMax)


def same(a, b):
    return all(close(x, y, 1e-4) for x, y in zip(a, b))


def short(values):
    return [round(x, 2) for x in values]


def right(doc, name, label, want, height):
    """`want`: what the feature made new measures; None: it is refused there, so the kept one may only stand on the top
    (or be out of date, with a reason)."""
    obj = doc.getObject(name)
    now = measure(obj)
    if want is not None:
        check(same(now, want) and not stale(doc), f"{label}: {short(now)}, meant {short(want)} ({list(obj.State)}, {obj.getStatusString()[:120]})")
    elif "Invalid" in obj.State:
        check(obj.getStatusString() not in ("", "Valid"), f"{label}: out of date, and says why: {obj.getStatusString()[:160]}")
    else:
        check(abs(now[5] - height) < 3, f"{label}: stands on the top at z {height}: centre {short(now[3:6])}")


def without_record(doc):
    """As the versions before PLAN-038 saved it: no hidden record of the faces."""
    for obj in doc.Objects:
        for prop in [p for p in obj.PropertiesList if p.endswith(("Link", "Kept", "Seen")) and obj.TypeId.endswith("Python")
                     and "Hidden" in (obj.getTypeOfProperty(p) + obj.getEditorMode(p))]:
            obj.removeProperty(prop)
    for obj in doc.Objects:
        obj.purgeTouched()


def surface(name, params, picked, edits=EDITS, first=20):
    for label, (edit, height) in edits.items():
        fresh = model(edit)
        made, _why = make(fresh, *params(picked(fresh.doc, height)))
        want = measure(fresh.doc.getObject(made)) if made else None
        env = model()
        made, why = make(env, *params(picked(env.doc, first)))
        if not check(made is not None, f"{name}: made {why}"):
            return
        doc, home = env.doc, measure(env.doc.getObject(made))
        saved = str(Path(folder) / f"{len(list(Path(folder).iterdir()))}.foamcad")
        doc.saveAs(saved)
        doc.openTransaction("Edit")
        edit(doc)
        doc.recompute()
        doc.commitTransaction()
        right(doc, made, f"{name}, {label}", want, height)
        doc.undo()
        doc.recompute()
        check(same(measure(doc.getObject(made)), home), f"{name}, {label}: Undo gives it back")
        doc.redo()
        doc.recompute()
        right(doc, made, f"{name}, {label}: Redo", want, height)
        FoamApp.closeDocument(doc.Name)
        for kind in ("opened", "a file without a record"):
            doc = FoamApp.openDocument(saved)
            if kind == "opened":
                check(not stale(doc) and same(measure(doc.getObject(made)), home), f"{name}: {kind}, nothing to rebuild")
            else:
                without_record(doc)
                old = saved.replace(".foamcad", "-old.foamcad")
                doc.saveAs(old)
                FoamApp.closeDocument(doc.Name)
                doc = FoamApp.openDocument(old)
            edit(doc)
            doc.recompute()
            right(doc, made, f"{name}, {label}: {kind}", want, height)
            FoamApp.closeDocument(doc.Name)


def gone(name, params, picked, first=20):
    env = model()
    made, why = make(env, *params(picked(env.doc, first)))
    if not check(made is not None, f"{name}: made {why}"):
        return
    ALL_GONE(env.doc)
    env.doc.recompute()
    obj = env.doc.getObject(made)
    check("Invalid" in obj.State and GONE in obj.getStatusString(),
          f"{name}, the face is gone: {list(obj.State)} {obj.getStatusString()[:160]}")
    notch((35, 15, 20), FAR)(env.doc)
    env.doc.recompute()
    check(not stale(env.doc), f"{name}: right again when the face is back ({list(obj.State)})")


def another_body():
    """A number is no name: the faces of a cylinder put in the place of a box are not those of the box."""
    from foamcad.cad.face_follow import find, name_of  # noqa: PLC0415

    doc = FoamApp.newDocument("Another")
    obj = doc.addObject("Part::Feature", "Body")
    for title, then, wanted in (("a cylinder", Part.makeCylinder(8, 20), {}),
                                ("the same box, larger", Part.makeBox(30, 25, 20), {2: [2], 3: [3], 6: [6]})):
        obj.Shape = Part.makeBox(20, 20, 20)
        old = obj.Shape.copy()
        names = {n: name_of(obj.Shape, f"Face{n}") for n in (2, 3, 6)}
        obj.Shape = then
        now = {n: find(names[n], old.Faces[n - 1], obj.Shape) for n in names}
        now = {n: found for n, found in now.items() if n != 6 or wanted}  # the top is where the old one lay
        check({n: f for n, f in now.items() if f} == wanted, f"a box replaced by {title}: its faces are now {now}")
    FoamApp.closeDocument(doc.Name)


def closed():
    """The other way round: the face had a hole, which goes away while the face moves. It may be lost, but not mistaken."""
    name, params = "Offset", SURFACES["Offset"]
    closing = notch((10, 10, 60), FAR, 30)
    fresh = model(closing)
    want = measure(fresh.doc.getObject(make(fresh, *params(top(fresh.doc, 30)))[0]))
    env = model(HOLED)
    made, _why = make(env, *params(top(env.doc, 20)))
    closing(env.doc)
    env.doc.recompute()
    obj = env.doc.getObject(made)
    check(same(measure(obj), want) or "Invalid" in obj.State and GONE in obj.getStatusString(),
          f"{name}, its hole closed and 10 higher: {short(measure(obj))}, meant {short(want)} or a reason ({list(obj.State)})")


def edge(doc, _height):
    """The upright edge at x 60, y 40, which no edit touches."""
    return [next(i for i, e in enumerate(doc.Body.Shape.Edges, 1) if abs(e.CenterOfMass.x - 60) < 1e-6
                 and abs(e.CenterOfMass.y - 40) < 1e-6 and e.BoundBox.ZLength > 1)]


FILLETS = {
    "Fillet (control: Part's own)": lambda e: ("CAD.FILLET", dict(base="Body", edges=e, radius=mm(4))),
    "Fillet through stations": lambda e: ("CAD.FILLET.VARIABLE", dict(
        base="Body", edges=e, radius_start=mm(3), radius_end=mm(5), stations=[{"at": 0.5, "radius": mm(6)}])),
    "Fillet by rows": lambda e: ("CAD.FILLET", dict(base="Body", rows=[{"edges": e, "radius": mm(4)}])),
    "Fillet by width": lambda e: ("CAD.FILLET", dict(base="Body", edges=e, width=mm(4))),
}


def pegged(doc):
    """The block with a peg, the notch cut from it last: the faces of the peg get other numbers."""
    peg = doc.addObject("Part::Cylinder", "Peg")
    peg.Radius, peg.Height, peg.Placement.Base = 3, 10, V(50, 32, 20)
    fuse = doc.addObject("Part::Fuse", "Pegged")
    fuse.Base, fuse.Tool = doc.Block, peg
    doc.Body.Base = fuse


def on_peg(name, command, params):
    out = []
    for early in (True, False):
        env = model(pegged if early else lambda doc: (pegged(doc), CORNER(doc)))
        shape = env.doc.Body.Shape
        faces = [i for i, f in enumerate(shape.Faces, 1) if f.BoundBox.ZMax > 29 and (
            f.BoundBox.ZMin > 29 or type(f.Surface).__name__ == "Cylinder")]
        root = [i for i, e in enumerate(shape.Edges, 1) if type(getattr(e, "Curve", None)).__name__ == "Circle"
                and abs(e.CenterOfMass.z - 20) < 1e-6]
        made, why = make(env, command, dict(base="Body", **params(faces, root, edge(env.doc, 20))))
        if not check(made is not None, f"{name}: made {why}"):
            return
        if early:
            CORNER(env.doc)
            env.doc.recompute()
        out.append((measure(env.doc.getObject(made)), stale(env.doc), env.doc.getObject(made).getStatusString()[:120]))
    check(same(out[0][0], out[1][0]) and not out[0][1], f"{name}, a corner cut off: {short(out[0][0])}, meant {short(out[1][0])} ({out[0][2]})")


def draft():
    """PartDesign's Draft of the back face, then a corner cut out of that face."""
    def build(edit=None):
        env = model(edit)
        doc = env.doc
        body = doc.addObject("PartDesign::Body", "Part")
        body.BaseFeature = doc.Body
        doc.recompute()
        base = body.Group[0]
        made = doc.addObject("PartDesign::Draft", "Draft")
        body.addObject(made)
        made.Base = (base, ["Face%d" % flat(base, "y", 40)])
        made.NeutralPlane = (base, ["Face%d" % flat(base, "z", 0)])
        made.Angle = 5
        doc.recompute()
        return doc, base, made

    back = notch((35, 15, 20), (-5, 30, 10))
    want = measure(build(back)[2])
    doc, base, made = build()
    check(made.Shape.Volume < base.Shape.Volume - 1, "Draft: made")
    back(doc)
    doc.recompute()
    ok = same(measure(made), want) and not stale(doc) or "Invalid" in made.State and made.getStatusString() not in ("", "Valid")
    check(ok, f"Draft, its face cut: V {made.Shape.Volume:.2f}, meant {want[1]:.2f} or a reason; without draft "
              f"{base.Shape.Volume:.2f} ({list(made.State)}, {made.getStatusString()[:120]})")


def jumped():
    """A file whose Offset had jumped to the side face before it was saved: nobody can tell from it which face was meant."""
    source = Path(__file__).resolve().parent / "fixtures" / "p38_jumped_face.foamcad"
    path = Path(folder) / "jumped.foamcad"
    shutil.copy(source, path)
    doc = Opened(FoamApp.openDocument(str(path))).doc
    doc.Notch.Placement.Base = V(-5, -5, 9)
    doc.recompute()
    offset = doc.Offset
    on_top = abs(offset.Shape.BoundBox.ZMin - 23) < 1e-6 and not stale(doc)
    check(on_top or "Invalid" in offset.State and GONE in offset.getStatusString(),
          f"on the top, or asks for the face: z {offset.Shape.BoundBox.ZMin:.1f}, {list(offset.State)} {offset.getStatusString()[:160]}")


def mean_plane():
    """A mean plane whose face is gone is in error itself, not only the driver it follows."""
    env = model()
    made = env.must("CAD.DATUM.MEAN_PLANE", references=top(env.doc, 20)).created[0].identifier
    saved = str(Path(folder) / "mean.foamcad")

    def lost(doc, when):
        plane = doc.getObject(made)
        said = plane.getStatusString()
        check("Invalid" in plane.State and GONE in said and plane.Label + "." in said and "Driver" not in said,
              f"{when}: the plane is in error and says why: {list(plane.State)} {said[:200]}")

    def found(doc, when, height=20):
        plane = doc.getObject(made)
        check(not stale(doc) and abs(plane.Placement.Base.z - height) < 1e-6, f"{when}: z {plane.Placement.Base.z}, {list(plane.State)}")

    doc = env.doc
    found(doc, "made")
    doc.openTransaction("Edit")
    ALL_GONE(doc)
    doc.recompute()
    doc.commitTransaction()
    lost(doc, "the face is gone")
    doc.saveAs(saved)
    doc.undo()
    doc.recompute()
    found(doc, "Undo")
    doc.redo()
    doc.recompute()
    lost(doc, "Redo")
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(saved)
    lost(doc, "opened")
    doc.getObject(made).touch()
    doc.recompute()
    lost(doc, "opened, the plane rebuilt alone")
    notch((35, 15, 20), FAR, 30)(doc)
    doc.recompute()
    found(doc, "the face is back, 10 higher", 30)
    FoamApp.closeDocument(doc.Name)


def patched():
    """F-24-9: Replace Face (NURBS) keeps the face it takes from the replacement and the one it replaces as numbers."""
    from rg7_nurbs_check import bumped, target_of  # noqa: PLC0415

    def model():
        env = Session("Patched")
        doc = env.doc
        base = doc.addObject("Part::Feature", "Base")
        base.Shape = Part.makeBox(10, 20, 30).toNurbs()
        top = base.Shape.Faces[target_of(base) - 1]
        for name, height in (("Low", 1), ("High", 4)):
            doc.addObject("Part::Feature", name).Shape = bumped(top, height)
        doc.addObject("Part::Feature", "Far").Shape = Part.makePlane(7, 9, V(300, 0, 0))
        sheets = doc.addObject("Part::Compound", "Sheets")
        sheets.Links = [doc.Low, doc.High]
        doc.recompute()
        made = env.must("DIRECT.REPLACE_FACE.NURBS", base="Base", face=target_of(base), replacement="Sheets",
                        replacement_face=1).created[0].identifier
        return env, made

    def swapped(doc):
        doc.Sheets.Links = [doc.High, doc.Low]

    def turned(doc):  # the same box imported again: its faces in the other order, and without names
        solid = Part.makeSolid(Part.Shell(doc.Base.Shape.Faces[::-1]))
        solid.ElementMap = {}
        doc.Base.Shape = solid

    for label, edit in {"the replacement's faces in another order": swapped, "the body's faces in another order": turned}.items():
        env, made = model()
        doc = env.doc
        want = measure(doc.getObject(made))
        saved = str(Path(folder) / f"patched-{edit.__name__}.foamcad")
        doc.saveAs(saved)
        for kind in ("", ": Undo", ": Redo", ": opened", ": a file without a record"):
            if kind == "":
                doc.openTransaction("Edit")
                edit(doc)
                doc.recompute()
                doc.commitTransaction()
            elif kind == ": Undo":
                doc.undo()
            elif kind == ": Redo":
                doc.redo()
            else:
                FoamApp.closeDocument(doc.Name)
                doc = FoamApp.openDocument(saved)
                if kind != ": opened":
                    without_record(doc)
                    doc.saveAs(saved.replace(".foamcad", "-old.foamcad"))
                    FoamApp.closeDocument(doc.Name)
                    doc = FoamApp.openDocument(saved.replace(".foamcad", "-old.foamcad"))
                check(not stale(doc), f"{label}{kind}: nothing to rebuild")
                edit(doc)
            doc.recompute()
            obj = doc.getObject(made)
            check(same(measure(obj), want) and not stale(doc),
                  f"{label}{kind}: {short(measure(obj))}, meant {short(want)} ({obj.getStatusString()[:160]})")
        FoamApp.closeDocument(doc.Name)
    env, made = model()
    env.doc.Sheets.Links = [env.doc.Far]
    env.doc.recompute()
    obj = env.doc.getObject(made)
    check("Invalid" in obj.State and GONE in obj.getStatusString(), f"the replacement's face is gone: {obj.getStatusString()[:160]}")


folder = tempfile.mkdtemp(prefix="foamcad-p38-lost-")
try:
    for case, params in SURFACES.items():
        section(case, surface, case, params, top)
        section(case + ": gone", gone, case, params, top)
    for case, params in FILLETS.items():
        section(case, surface, case, params, edge, {"a corner cut off": EDITS["a corner cut off"]})
    section("on a peg", on_peg, "Fillet that keeps the peg", "CAD.FILLET",
            lambda faces, root, edges: dict(edges=edges, radius=mm(4), keep_features=faces))
    section("on a peg", on_peg, "Rolling ball round the peg", "CAD.FILLET",
            lambda faces, root, edges: dict(edges=root, radius=mm(2), method="rolling_ball"))
    section("on a peg", on_peg, "Pattern of the peg's faces", "CAD.PATTERN.LINEAR",
            lambda faces, root, edges: dict(axis="X", count=2, spacing=mm(-12), faces=faces))
    section("another body", another_body)
    section("a hole closes", closed)
    section("PartDesign Draft", draft)
    section("a file saved after the jump", jumped)
    section("Replace Face (NURBS)", patched)
    section("Mean Plane", mean_plane)
finally:
    for open_doc in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(open_doc)
    shutil.rmtree(folder, ignore_errors=True)
finish("p38_lost_face_native_check")
