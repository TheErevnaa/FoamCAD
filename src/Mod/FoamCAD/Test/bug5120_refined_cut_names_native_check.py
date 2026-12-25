# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check of BUG-5120: the element names of refined Part::Cut and Part::Fuse chains stay short.

A shape made from plain boxes only had no string table. Each name of a merged face then held the names of all its pieces
in full: they doubled at every cut that made a groove wider (400,000 characters after 12 cuts). The names are numbers of
the document's string table now, so a link of an earlier file has to be found under its new name.

fixtures/bug5120_cut_116.foamcad and bug5120_fuse_116.foamcad were saved by the released 1.1.6: FOAMCAD_5120_MAKE=<folder>
makes this script write them instead of checking.

    python Distribution/run_checks.py --filter bug5120_refined_cut_names_native_check --no-units
"""

import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

import FoamApp
import Part
from FoamApp import Vector as V

FIXTURES = Path(__file__).resolve().parent / "fixtures"
RESULTS, FAILED = [], []


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    if ok:
        print(f"[PASS] BUG-5120 {label}", flush=True)
    else:  # at the end, because the evidence keeps the last lines only
        FAILED.append(f"[FAIL] BUG-5120 {label}  ({str(detail)[:900]})")


def box(doc, name, size, at):
    made = doc.addObject("Part::Box", name)
    made.Length, made.Width, made.Height = size
    made.Placement.Base = at
    return made


def join(doc, kind, name, base, tool):
    made = doc.addObject(kind, name)
    made.Base, made.Tool, made.Refine = base, tool, True
    return made


def number_at(shape, kind, point):
    probe = Part.Vertex(point)
    hits = [i for i, e in enumerate(getattr(shape, kind + "s"), 1) if e.distToShape(probe)[0] < 1e-6]
    return f"{kind}{hits[0]}" if len(hits) == 1 else f"{len(hits)} at {point}"


def subs(value):
    value = value[0] if isinstance(value, list) else value
    return [str(s).rsplit(".", 1)[-1] for s in ([value[1]] if isinstance(value[1], str) else value[1])]


# ---------------------------------------------------------------- long chains

def chain(kind, tool, ends, longer):
    """24 steps, each on the faces of the one before; links at the end follow an edit at the start."""
    doc = FoamApp.newDocument("Chain")
    last = box(doc, "Plate", (300, 40, 20), V(0, 0, 0))
    lengths = []
    for i in range(24):
        size, at = tool(i)
        last = join(doc, kind, f"Step{i}", last, box(doc, f"Tool{i}", size, at))
        doc.recompute()
        lengths.append(max(len(str(name)) for name in last.Shape.ElementMap))
        if lengths[-1] > 3000:  # doubled at every step
            break
    check(f"{kind}, 24 steps: the names stay short", len(lengths) == 24 and lengths[-1] < 100, lengths)
    if len(lengths) == 24:
        mark = doc.addObject("App::FeaturePython", "Marks")
        mark.addProperty("App::PropertyLinkSub", "Ref")
        mark.Ref = (last, [number_at(last.Shape, "Face", at) for at in ends(300)])
        doc.recompute()
        doc.Plate.Length = longer
        doc.recompute()
        want = [number_at(last.Shape, "Face", at) for at in ends(longer)]
        check(f"{kind}, 24 steps: links at the end follow an edit at the start", subs(mark.Ref) == want, (subs(mark.Ref), want))
    FoamApp.closeDocument(doc.Name)


def chains():
    chain("Part::Cut", lambda i: ((10, 44, 8), V(10 + 8 * i, -2, 14)),  # a groove made wider
          lambda x: (V(100, 20, 14), V(10, 20, 17), V(204, 20, 17), V(x, 20, 10), V(5, 20, 20)), 310)
    chain("Part::Fuse", lambda i: ((10, 40, 8), V(10 + 8 * i, 0, 18)),  # a step made longer
          lambda x: (V(100, 20, 26), V(10, 20, 23), V(204, 20, 23), V(x, 20, 10), V(5, 20, 20)), 310)


# ---------------------------------------------------------------- a file of 1.1.6

def places(doc):
    """What is linked -> (kind, a point on it): the merged face of three tools, its walls, faces and edges of the plate."""
    a, c, plate = doc.Tool0, doc.Tool2, doc.Plate
    z = a.Placement.Base.z if doc.Body.TypeId == "Part::Cut" else a.Placement.Base.z + a.Height.Value
    wall = (z + plate.Height.Value) / 2
    left, right = a.Placement.Base.x, c.Placement.Base.x + c.Length.Value
    return {"Floor": ("Face", V(left + 5, 20, z)), "Left": ("Face", V(left, 20, wall)), "Right": ("Face", V(right, 20, wall)),
            "End": ("Face", V(plate.Length, 20, 5)), "Top": ("Face", V(left - 1, 20, plate.Height)),
            "FloorEdge": ("Edge", V(right, 20, z)), "EndEdge": ("Edge", V(plate.Length, 20, plate.Height))}


def build(doc, kind):
    cut = kind == "Part::Cut"
    last = box(doc, "Plate", (100, 40, 20), V(0, 0, 0))
    for i in range(3):
        tool = box(doc, f"Tool{i}", (10, 44 if cut else 40, 8), V(10 + 8 * i, -2 if cut else 0, 14 if cut else 18))
        last = join(doc, kind, "Body" if i == 2 else f"Step{i}", last, tool)
    doc.recompute()
    on = {name: number_at(last.Shape, *place) for name, place in places(doc).items()}
    side = doc.addObject("Part::Fillet", "Round")
    side.Base, side.Edges = last, [(int(on["EndEdge"][4:]), 2.0, 2.0)]
    corner = doc.addObject("Part::Chamfer", "Bevel")
    corner.Base, corner.Edges = last, [(int(on["FloorEdge"][4:]), 1.0, 1.0)]
    hollow = doc.addObject("Part::Thickness", "Hollow")
    hollow.Faces, hollow.Value = (last, [on["End"]]), -1.0
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    sketch.AttachmentSupport, sketch.MapMode = [(last, (on["Floor"],))], "FlatFace"
    doc.recompute()
    for name, place in places(doc).items():
        for prefix, body in (("On", last), ("Far", side)):  # far: on what was made of the body
            if body is last or name in ("Floor", "Left", "Right", "FloorEdge"):
                mark = doc.addObject("App::FeaturePython", prefix + name)
                mark.addProperty("App::PropertyLinkSub", "Ref")
                mark.Ref = (body, [number_at(body.Shape, *place)])
    doc.recompute()


def named(doc):
    out = {"Round": subs(doc.Round.EdgeLinks), "Bevel": subs(doc.Bevel.EdgeLinks), "Hollow": subs(doc.Hollow.Faces),
           "Sketch": subs(doc.Sketch.AttachmentSupport)}
    out.update({o.Name: subs(o.Ref) for o in doc.Objects if o.Name.startswith(("On", "Far"))})
    return out


def wrong(doc):
    at, out = places(doc), {}
    for name, got in named(doc).items():
        place = {"Round": "EndEdge", "Bevel": "FloorEdge", "Hollow": "End", "Sketch": "Floor"}.get(
            name, name.replace("On", "", 1).replace("Far", "", 1))
        want = [number_at((doc.Round if name.startswith("Far") else doc.Body).Shape, *at[place])]
        if got != want:
            out[name] = (got, "not", want)
        elif {"Invalid", "Error"} & set(doc.getObject(name).State):
            out[name] = doc.getObject(name).State
    return out


EDITS = {
    "plate longer": lambda d: setattr(d.Plate, "Length", 110),
    "first tool to the left": lambda d: (setattr(d.Tool0, "Length", 13), setattr(d.Tool0.Placement, "Base", d.Tool0.Placement.Base - V(3, 0, 0))),
    "last tool longer": lambda d: setattr(d.Tool2, "Length", 14),
    "plate higher": lambda d: setattr(d.Plate, "Height", 21),
}


def after_edits(doc, label):
    doc.UndoMode = 1
    doc.clearUndos()
    first = named(doc)
    for name, change in EDITS.items():
        doc.openTransaction("edit")
        change(doc)
        doc.recompute()
        doc.commitTransaction()
        check(f"{label}, {name}: every link is right", not wrong(doc), wrong(doc))
    for step in ("undo", "redo"):
        for _ in EDITS:
            getattr(doc, step)()
            doc.recompute()
            check(f"{label}, {step}: every link is right", not wrong(doc), wrong(doc))
        if step == "undo":
            check(f"{label}, all undone: the links of the start", named(doc) == first, (named(doc), first))


def new_document(kind):
    doc = FoamApp.newDocument("New")
    build(doc, kind)
    check(f"new {kind}: made right", not wrong(doc), wrong(doc))
    after_edits(doc, f"new {kind}")
    FoamApp.closeDocument(doc.Name)


def old_file(kind):
    from unittest import mock  # noqa: PLC0415

    from foamcad.cad import material_names  # noqa: PLC0415

    name, told = f"bug5120_{kind[6:].lower()}_116.foamcad", []

    def opened(path):
        with mock.patch.object(material_names, "_warn", side_effect=lambda _line, words: told.append(words)):
            return FoamApp.openDocument(str(path), True)

    with tempfile.TemporaryDirectory() as folder:
        path = Path(shutil.copy(FIXTURES / name, Path(folder) / "old.foamcad"))
        saved = path.read_bytes()
        doc = opened(path)
        check(f"{name}, opened: every link is right", not wrong(doc), wrong(doc))
        check(f"{name}, opened: nothing said, nothing waits, the file as it was",
              not told and not [o.Name for o in doc.Objects if "Touched" in o.State] and path.read_bytes() == saved, told)
        after_edits(doc, f"{name}, opened")
        doc.saveAs(str(Path(folder) / "again.foamcad"))
        FoamApp.closeDocument(doc.Name)
        doc = opened(Path(folder) / "again.foamcad")
        check(f"{name}, saved and opened again: right, and nothing said", not told and not wrong(doc), (told, wrong(doc)))
        doc.Plate.Length = 105
        doc.recompute()
        check(f"{name}, saved and opened again, plate shorter: every link is right", not wrong(doc), wrong(doc))
        FoamApp.closeDocument(doc.Name)


if os.environ.get("FOAMCAD_5120_MAKE"):
    for fixture in ("Part::Cut", "Part::Fuse"):
        made = FoamApp.newDocument("Names5120")
        build(made, fixture)
        made.CreatedBy = made.LastModifiedBy = ""
        made.saveAs(str(Path(os.environ["FOAMCAD_5120_MAKE"]) / f"bug5120_{fixture[6:].lower()}_116.foamcad"))
        print("wrote", fixture, "wrong:", wrong(made), named(made), flush=True)
        FoamApp.closeDocument(made.Name)
else:
    for title, step in (("chains", chains), ("new cut", lambda: new_document("Part::Cut")), ("new fuse", lambda: new_document("Part::Fuse")),
                        ("old cut", lambda: old_file("Part::Cut")), ("old fuse", lambda: old_file("Part::Fuse"))):
        try:
            step()
        except Exception:  # noqa: BLE001
            check(f"{title} ran to the end", False, traceback.format_exc()[-800:])
    print("\n".join(FAILED))
    print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
sys.stdout.flush()
