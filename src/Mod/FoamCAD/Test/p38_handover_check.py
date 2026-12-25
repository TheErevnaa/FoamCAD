# SPDX-License-Identifier: LGPL-2.1-or-later
"""What FoamCAD hands to a mesher or solver stands where the model shows it, whatever holds it (PLAN-038).

- F-11-3, F-9-8: every file of the CFD geometry, the FoamMesh section, the exact and tessellated geometry and the
  package, for a body in every kind of container. An overlap of two bodies is refused where the model shows it only.
- Walls on a level (F-9-16) and the occurrences of an assembly whose faces are all named are handed over; the hidden
  original an occurrence stands for needs no names.
- F-9-12: a hidden body with named faces is handed over, as it is exported.
- F-9-19, F-11-5: after a region is renamed, the file of the old name is gone; a file the user put there stays.
- F-16-17: a package that is refused half way leaves no files.

Controls: the loose body, the part at the origin, the moved Body, walls without a level.

Run: Distribution/run_checks.py --filter p38_handover_check
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import p38_export_cases as cases  # noqa: E402
from p38_export_cases import CONTAINERS, SIZE, Model, around, at, box, check, file_box, mm, near, part, place, short  # noqa: E402

HANDOVERS = ("PUB.CFD_GEOMETRY", "PUB.FOAMMESH_SECTION", "PUB.GENERATE_EXACT", "PUB.GENERATE_TESSELLATION",
             "PUB.PUBLISH_PACKAGE")


def name_faces(model, bodies):
    """One surface region for each body, "skin_<body>", and one volume; what a command refused, else ''."""
    refused = []
    for index, body in enumerate(bodies):
        faces = len(cases.Part.getShape(model.doc.getObject(body)).Faces)
        for op, params in (
                ("SEM.SURFACE.CREATE", {"name": "skin_" + body, "role": "wall",
                                        "members": ["%s.Face%d" % (body, n + 1) for n in range(faces)]}),
                ("SEM.VOLUME.CREATE", {"name": "vol_" + body, "members": [body],
                                       "role": "solid_volume" if index else "fluid_volume"})):
            result = model.run(op, **params)
            if not result.succeeded:
                refused.append("%s %s: %s" % (op, body, result.message))
    return "; ".join(refused)


def handed_over(label, model, truth, operations=HANDOVERS):
    """Every geometry file of every hand-over covers its bodies; the files are in mm or in metres."""
    refused = name_faces(model, truth)
    check("%s: the faces are named" % label, not refused, refused)
    for op in operations:
        folder = Path(tempfile.mkdtemp())
        result = model.run(op, output_dir=str(folder))
        if not result.succeeded:
            check("%s, %s" % (label, op), False, "refused: %s" % result.message)
            continue
        wrong, files = [], [p for p in sorted(folder.rglob("*")) if p.suffix in (".stl", ".step", ".brep", ".obj")]
        for path in files:
            body = next((b for b in truth if path.stem.lower() == "skin_" + b.lower()), None)
            wanted = truth[body] if body else around(truth.values())
            found = file_box(path)
            if not near(found, wanted) and not near([1000 * v for v in found], wanted, 1.0):
                wrong.append("%s %s" % (path.name, [round(v, 4) for v in found]))
        check("%s, %s" % (label, op), files and not wrong,
              "%s; the model shows %s (mm)" % (wrong or "no geometry file", short(around(truth.values()))))
        for sent in (a.payload for a in result.artifacts if a.kind == "foammesh_section"):
            blocking = [f["message"] for f in sent["validation"]["findings"] if f["severity"] == "blocking"]
            check("%s, %s: nothing blocks it" % (label, op), not blocking, blocking)


def containers():
    for name, build in CONTAINERS.items():
        model = Model(build)
        handed_over(name, model, model.truth)
        model.close()


def levels():
    for on_a_level in (False, True):
        model = Model()
        level = {"level": model.made("CAD.BIM.LEVEL", label="Ground", elevation=mm(0)).Name} if on_a_level else {}
        walls = [model.wall(**level), model.wall((0, 5000, 0), (3000, 5000, 0), **level)]
        truth = {walls[0].Name: [0, -100, 0, 4000, 100, 3000], walls[1].Name: [0, 4900, 0, 3000, 5100, 3000]}
        handed_over("F-9-16 walls on a level" if on_a_level else "control: walls without a level", model, truth,
                    HANDOVERS[:3])
        model.close()


def occurrences():
    model = Model(lambda doc: box(doc, "K") and box(doc, "C", size=(30, 20, 10)) and {})
    held = model.made("CAD.ASSEMBLY.CREATE", name="Asm")
    first = model.made("CAD.ASSEMBLY.INSERT", assembly=held.Name, source="K", position=[mm(0), mm(0), mm(0)])
    second = model.made("CAD.ASSEMBLY.INSERT", assembly=held.Name, source="C", position=[mm(500), mm(0), mm(0)])
    handed_over("two occurrences in an assembly", model,
                {first.Name: place(SIZE), second.Name: place((30, 20, 10), at(500))})
    model.close()


def links():
    """Each link carries the names of its own faces: to a hidden original, to a part of two bodies, twice to one body."""
    def build(doc):
        cases.link(doc, "One", box(doc, "Original", at(-1000)), at(500))
        cases.link(doc, "Two", doc.Original, at(700))
        cases.link(doc, "Pair", part(doc, "Held", at(-2000), box(doc, "A"), box(doc, "B", at(200), (30, 20, 10))), at(1000))
        doc.Original.Visibility = doc.Held.Visibility = False
        return {"One": place(SIZE, at(500)), "Two": place(SIZE, at(700)),
                "Pair": around([place(SIZE, at(1000)), place((30, 20, 10), at(1200))])}

    model = Model(build)
    handed_over("links", model, model.truth, HANDOVERS[:2])
    model.close()


def window():
    model = Model()
    wall = model.wall()
    pane = model.made("CAD.BIM.OPENING", kind="window", wall=wall.Name, offset=mm(500))
    handed_over("a wall and its window", model, {
        o.Name: [getattr(cases.Part.getShape(o).BoundBox, k) for k in ("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax")]
        for o in (wall, pane)}, HANDOVERS[:2])
    model.close()


def overlap():
    """F-11-3: two bodies share volume when they do so in the model, not when they would at their own origins."""
    for label, where, other, meets in (("in the model only", at(500), at(550), True),
                                       ("at their own origins only", at(500), at(50), False),
                                       ("nowhere", at(500), at(200), False)):
        model = Model(lambda doc: part(doc, "P", where, box(doc, "A")) and box(doc, "B", other) and {})
        name_faces(model, ["A", "B"])
        for op in ("PUB.GENERATE_EXACT", "PUB.CFD_GEOMETRY"):
            result = model.run(op, output_dir=tempfile.mkdtemp())
            check("F-11-3 bodies that overlap %s, %s is %s" % (label, op, "refused" if meets else "written"),
                  result.succeeded is not meets and (not meets or ("A" in result.message and "B" in result.message)),
                  result.message)
        model.close()


def hidden():
    for shown in (True, False):
        model = Model(lambda doc: box(doc, "A") and box(doc, "B", at(200)) and {})
        model.doc.B.Visibility = shown
        handed_over("control: two shown bodies" if shown else "F-9-12 one of two bodies hidden", model,
                    {"A": place(SIZE), "B": place(SIZE, at(200))}, HANDOVERS[:3])
        model.close()


def refused():
    """F-16-17: a hand-over refused half way leaves nothing in the folder and what was there alone."""
    from foamcad.publish import handlers  # noqa: PLC0415

    def broken(_ctx):
        raise handlers.PublishError("refused half way")

    for op in ("PUB.PUBLISH_PACKAGE", "PUB.EXPORT_FOR_SOLVER"):
        model = Model(lambda doc: box(doc, "A") and {})
        name_faces(model, ["A"])
        good, handlers.generate_manifest = handlers.generate_manifest, broken
        folder = Path(tempfile.mkdtemp())
        try:
            for label, target in (("a new folder", folder / "new"), ("a folder with files", folder)):
                if target == folder:
                    (folder / "geometry.step").write_text("old")
                result = model.run(op, output_dir=str(target))
                left = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))
                check("F-16-17 %s into %s" % (op, label), not result.succeeded and "half way" in result.message and
                      left == ([] if target != folder else ["geometry.step"]), "%s, %s" % (left, result.message))
            check("F-16-17 %s keeps the old file" % op, (folder / "geometry.step").read_text() == "old")
        finally:
            handlers.generate_manifest = good
        result = model.run(op, output_dir=str(folder))
        paths = [Path(a.path) for a in result.artifacts if a.path]
        check("control: %s writes its files where the answer says" % op, result.succeeded and paths
              and all(p.is_file() and folder in p.parents for p in paths) and not list(folder.glob(".foamcad*")),
              "%s %s" % (result.message, paths))
        model.close()


def renamed():
    for op in ("PUB.CFD_GEOMETRY", "PUB.EXPORT_FOR_SOLVER"):
        model = Model(lambda doc: box(doc, "A") and {})
        model.run("SEM.SURFACE.CREATE", name="inlet", role="inlet", members=["A.Face1"])
        model.run("SEM.SURFACE.CREATE", name="skin", role="wall", members=["A.Face%d" % n for n in range(2, 7)])
        model.run("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["A"])
        folder = Path(tempfile.mkdtemp())
        result = model.run(op, output_dir=str(folder))
        old = [p for p in folder.rglob("inlet.stl")]
        check("control: %s writes the region's file" % op, result.succeeded and len(old) == 1, result.message)
        if not old:
            continue
        own = old[0].with_name("mine.stl")
        own.write_text("the user's")
        region = next(key for key, region in model.regions.regions.items() if region.export_name == "inlet")
        result = model.run("SEM.RENAME.EXPORT", region=str(region), name="intake")
        check("control: the region is renamed", result.succeeded, result.message)
        result = model.run(op, output_dir=str(folder))
        names = sorted(p.name for p in old[0].parent.glob("*.stl"))
        check("F-9-19 %s again: the new file is there, the old one is gone" % op,
              result.succeeded and "intake.stl" in names and "inlet.stl" not in names, "%s %s" % (names, result.message))
        check("control: %s again keeps the user's own file" % op, own.exists() and own.read_text() == "the user's", names)
        model.close()


if __name__ == "__main__" or globals().get("__spec__") is None or any(
        a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    raise SystemExit(cases.finish([containers, levels, occurrences, links, window, overlap, hidden, refused, renamed]))
