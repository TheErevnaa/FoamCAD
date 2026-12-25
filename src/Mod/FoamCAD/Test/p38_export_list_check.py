# SPDX-License-Identifier: LGPL-2.1-or-later
"""A default export writes every body of the model once, and says what it leaves out (PLAN-038).

- F-9-1..F-9-4: a body stays when another object only refers to it: a window, a space, a section plane, a linked copy;
  the same for a mirrored copy and a Pull to a new body.
- F-9-12: hiding is display only. Hidden bodies are written and named in the answer, at the top level and in a part.
- F-33-1: of a history of features only its result is written, for a component, its links and the whole model.
- A BIM space goes to STEP and STL only when it was picked; the answer names it.
- F-9-10: a name with a backslash. F-9-13: a receipt that cannot be written leaves the old file alone.

Controls: a feature replaces its operands, a Body is written once, the hidden original of a linked copy stays out,
walls on a level are written once and by name (their IFC side, F-9-16, is in p38_ifc_export_check).

Run: Distribution/run_checks.py --filter p38_export_list_check
"""
import json
import math
import os
import re
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import p38_export_cases as cases  # noqa: E402
from p38_export_cases import (  # noqa: E402
    FAR, SIZE, V, Model, around, at, box, check, file_box, file_volume, link, mm, near, part, short)


def shown(obj):
    bounds = obj.Shape.BoundBox
    return [bounds.XMin, bounds.YMin, bounds.ZMin, bounds.XMax, bounds.YMax, bounds.ZMax]


def written(label, model, bodies, formats=("step", "stl"), says=(), **params):
    """The files hold exactly *bodies* (loose objects, or (box, volume)): their common box and their volumes together."""
    rows = [b if isinstance(b, tuple) else (shown(b), b.Shape.Volume) for b in bodies]
    wanted, volume = around(r[0] for r in rows), sum(r[1] for r in rows)
    for ext in formats:
        result, path = model.export(ext, **params)
        if not result.succeeded:
            check("%s, %s" % (label, ext), False, "refused: %s" % result.message)
            continue
        found, held = file_box(path), file_volume(path)
        check("%s, %s" % (label, ext), near(found, wanted) and abs(held - volume) <= 1e-3 * volume,
              "%s with %.0f mm3, wanted %s with %.0f mm3" % (short(found), held, short(wanted), volume))
        warned = [str(w) for w in result.warnings or ()]
        for words in says:
            check("%s, %s: the answer says %s" % (label, ext, " ".join(words)),
                  any(all(word.lower() in text.lower() for word in words) for text in warned), warned)


def referred():
    model = Model()
    wall = model.wall()
    written("control: a wall", model, [wall])
    window = model.made("CAD.BIM.OPENING", kind="window", wall=wall.Name, offset=mm(500))
    door = model.made("CAD.BIM.OPENING", kind="door", wall=wall.Name, offset=mm(2500))
    written("F-9-1 wall, window and door", model, [wall, window, door])
    model.close()

    model = Model()
    corners = [(0, 0, 0), (4000, 0, 0), (4000, 3000, 0), (0, 3000, 0)]
    walls = [model.wall(a, b) for a, b in zip(corners, corners[1:] + corners[:1])]
    written("control: four walls", model, walls)
    space = model.made("CAD.BIM.SPACE", boundaries=[w.Name for w in walls])
    written("F-9-2 a space on four walls", model, walls, says=[("not written", space.Label)])
    written("control: the space picked by itself", model, [space], objects=[space.Name])
    model.close()

    model = Model()
    wall = model.wall()
    model.made("CAD.BIM.SECTION_PLANE", axis="Z", origin=[mm(0), mm(0), mm(1500)], objects=[wall.Name])
    written("F-9-3 a section plane over a wall", model, [wall])
    model.close()

    model = Model(lambda doc: link(doc, "L", box(doc, "A"), FAR) and {})
    written("F-9-4 a body and its linked copy", model, [model.doc.A, (cases.place(SIZE, FAR), 200000)])
    model.doc.A.Visibility = False
    written("the hidden original of a linked copy stays out", model, [(cases.place(SIZE, FAR), 200000)],
            says=[("not written", "A")])
    model.close()

    from foamcad.publish.model_bodies import left_out  # noqa: PLC0415

    model = Model(lambda doc: box(doc, "A") and box(doc, "StandIn", at(200)) and {})
    model.doc.StandIn.addProperty("App::PropertyLink", "BoundInput")
    model.doc.StandIn.BoundInput, model.doc.StandIn.Visibility = model.doc.A, False
    check("the stand-in of a feature's input is no body", left_out(model.doc.StandIn) == "", left_out(model.doc.StandIn))
    model.close()

    model = Model(lambda doc: link(doc, "L", part(doc, "P", at(), box(doc, "A")), FAR) and {})
    written("a part and its linked copy", model, [model.doc.A, (cases.place(SIZE, FAR), 200000)])
    model.close()

    model = Model(lambda doc: link(doc, "Row", box(doc, "A"), FAR) and {})
    model.doc.Row.ElementCount = 2
    model.doc.Row.PlacementList = [at(), at(200)]
    model.doc.recompute()
    written("a body and a link array of it, its elements in the tree", model, [model.doc.A, model.doc.Row])
    model.close()

    model = Model()
    source = box(model.doc, "A", at(20))
    mirror = model.doc.addObject("Part::Mirroring", "M")
    mirror.Source, mirror.Normal = source, V(1, 0, 0)
    model.doc.recompute()
    written("a body and its mirrored copy", model, [source, mirror])
    model.close()

    for policy in ("new_body", "join"):
        model = Model(lambda doc: box(doc, "A") and {})
        pulled = model.made("DIRECT.PULL.PLANAR", base="A", faces=[6], distance=mm(5), result_policy=policy,
                            **({"target_body": "A"} if policy == "join" else {}))
        written("a Pull to a new body" if policy == "new_body" else "control: a joined Pull replaces the body", model,
                [model.doc.A, pulled] if policy == "new_body" else [pulled])
        model.close()


def replaced():
    model = Model()
    cut = model.doc.addObject("Part::Cut", "Cut")
    cut.Base, cut.Tool = box(model.doc, "A"), box(model.doc, "B", at(50))
    model.doc.recompute()
    written("control: a Cut replaces its operands", model, [cut])
    model.close()
    model = Model(cases.moved_body)
    written("control: a Body is written once", model, [model.doc.A])
    model.close()


def levels():
    for names in (False, True):
        model = Model()
        level = {"level": model.made("CAD.BIM.LEVEL", label="Ground", elevation=mm(0)).Name} if names else {}
        walls = [model.wall(label="North", **level), model.wall((0, 5000, 0), (3000, 5000, 0), label="South", **level)]
        label = "control: walls %s a level" % ("on" if names else "without")
        written(label, model, walls)
        result, path = model.export("step")
        text = path.read_text(encoding="latin-1") if result.succeeded else ""
        products = re.findall(r"PRODUCT\('([^']*)'", text)
        check("%s are parts of the STEP file by name" % label, {"North", "South"} <= set(products),
              products or result.message)
        model.close()

    model = Model()
    floors = [model.made("CAD.BIM.LEVEL", label="Floor %d" % n, elevation=mm(3000 * n)) for n in range(2)]
    building = model.made("CAD.BIM.HIERARCHY", kind="building", members=[f.Name for f in floors], label="House")
    walls = [model.wall((0, 0, 3000 * n), (4000, 0, 3000 * n), level=f.Name) for n, f in enumerate(floors)]
    written("control: a level at 3 m", model, walls)
    written("control: a level at 3 m, the building picked", model, walls, objects=[building.Name])
    written("control: a level at 3 m, picked itself", model, walls[1:], objects=[floors[1].Name])
    model.close()


#: Block > Fillet > Chamfer of `history`: a box of 60 x 40 x 20 mm, one edge rounded with 5 mm, one cut by 4 mm
STAGED = 48000 - (25 - math.pi * 25 / 4) * 20 - 8 * 20


def staged(model):
    """The component round the last feature of a history of three."""
    doc = model.doc
    box(doc, "Block", size=(60, 40, 20))
    doc.recompute()

    def edge(obj, point):
        vertex = cases.Part.Vertex(*point)
        return 1 + min(range(len(obj.Shape.Edges)), key=lambda i: obj.Shape.Edges[i].distToShape(vertex)[0])

    fillet = model.made("CAD.FILLET", base="Block", edges=[edge(doc.Block, (60, 40, 10))], radius=mm(5))
    chamfer = model.made("CAD.CHAMFER", base=fillet.Name, edges=[edge(fillet, (0, 0, 10))], distance=mm(4))
    result = model.run("CAD.COMPONENT.CREATE", objects=[chamfer.Name], label="Comp")
    if not result.succeeded:
        raise RuntimeError(result.message)
    return next(o for o in doc.Objects if o.TypeId == "App::Part"), [doc.Block, fillet]


def solids_in(path):
    """(volume, faces) of a B-rep file, (volume, None) of a mesh file, (None, meshes) of a glTF file."""
    ext = path.suffix.lower()
    if ext == ".glb":
        raw = path.read_bytes()
        return None, sum("mesh" in n for n in json.loads(raw[20:20 + int.from_bytes(raw[12:16], "little")])["nodes"])
    if ext in (".stl", ".3mf", ".ply", ".obj"):
        return cases.Mesh.Mesh(str(path)).Volume, None
    shape = cases.Part.read(str(path))
    return sum(s.Volume for s in shape.Solids) if shape.Solids else None, len(shape.Faces)


def history():
    """F-33-1: of a feature history in a component only the final result is written, whatever is shown."""
    model = Model()
    part_, stages = staged(model)
    group = part(model.doc, "Asm", at(), link(model.doc, "Again", part_, FAR), kind="Assembly::AssemblyObject")
    model.doc.recompute()
    for shown_ in ("as made", "rolled back and forward", "every stage shown"):
        if shown_ == "rolled back and forward":
            for params in ({"to": "Block"}, {"roll_forward": True}):
                result = model.run("CAD.HISTORY.ROLLBACK", **params)
                check("control: %s" % params, result.succeeded, result.message)
        elif shown_ == "every stage shown":
            for obj in stages:
                obj.Visibility = True
        for label, names, count in (("the component", [part_.Name], 1), ("an assembly that links it", [group.Name], 1),
                                    ("the whole model", None, 2)):
            for ext in ("step", "igs", "brep", "stl", "obj", "3mf", "ply", "glb"):
                result, path = model.export(ext, **({"objects": names} if names else {}))
                line = "F-33-1 %s, %s, %s" % (shown_, label, ext)
                if not result.succeeded:
                    check(line, False, "refused: %s" % result.message)
                    continue
                volume, faces = solids_in(path)
                wanted = {"glb": count}.get(ext, 8 * count)
                check(line, (volume is None or abs(volume - count * STAGED) <= 1e-3 * STAGED)
                      and faces in (None, wanted), "%s mm3 and %s faces, wanted %.0f and %d" % (
                          volume, faces, count * STAGED, wanted))
    model.close()


def hidden():
    def fill(doc):
        box(doc, "Seen")
        box(doc, "Unseen", at(200))
        return {}

    everything = [(cases.place(SIZE), 200000), (cases.place(SIZE, at(200)), 200000)]
    model = Model(fill)
    written("control: two shown bodies", model, everything, ("step", "stl", "brep"))
    model.doc.Unseen.Visibility = False
    written("F-9-12 a hidden body", model, everything, ("step", "stl", "brep"), says=[("hidden", "Unseen")])
    model.close()
    model = Model(fill)
    part(model.doc, "P", at(), model.doc.Seen, model.doc.Unseen)
    model.doc.recompute()
    written("control: a part with two shown members", model, everything, ("step", "stl", "brep"))
    model.doc.Unseen.Visibility = False
    model.doc.recompute()
    written("F-9-12 a hidden member of a shown part", model, everything, ("step", "stl", "brep"),
            says=[("hidden", "Unseen")])
    model.close()


def names_and_receipt():
    for name in ("Rib 2", "Rib\\2"):
        model = Model(lambda doc: box(doc, "A") and {})
        model.doc.A.Label = name
        result, _path = model.export("step")
        check("%s a body named %s goes to STEP" % ("F-9-10" if "\\" in name else "control:", name), result.succeeded,
              result.message)
        model.close()

    for locked in (False, True):
        model = Model(lambda doc: box(doc, "A") and {})
        _result, path = model.export("stl")
        receipt = Path(str(path) + ".json")
        path.write_text("old")
        if locked:
            os.chmod(receipt, stat.S_IREAD)
        result = model.run("DOC.EXPORT.STL", path=str(path), overwrite=True)
        os.chmod(receipt, stat.S_IWRITE | stat.S_IREAD)
        kept = path.read_text() == "old"
        check("F-9-13 a refused export keeps the old file" if locked else "control: an export replaces the old file",
              kept is not result.succeeded, "%s, old file kept: %s" % (result.message, kept))
        model.close()


if __name__ == "__main__" or globals().get("__spec__") is None or any(
        a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    raise SystemExit(cases.finish([referred, replaced, levels, history, hidden, names_and_receipt]))
