# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 21d, F-9-11 and F-9-14: a coloured body comes back whole from glTF, and a DXF that is cut off is said.

The lines named "control" are right without the cure. Headless; run through Distribution/run_checks.py.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from p38_l21d_scene import Scene, V, box_of, check, folder, run_scenes, said  # noqa: E402

RED, BLUE = (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)


def gltf():
    """With the preference that joins the parts of a file off and on: it is on in the window."""
    import FoamApp  # noqa: PLC0415

    settings = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Import/hSTEP")
    before = settings.GetBool("ReadShapeCompoundMode")
    try:
        for joined in (False, True):
            settings.SetBool("ReadShapeCompoundMode", joined)
            gltf_colours(", parts joined" if joined else "")
    finally:
        settings.SetBool("ReadShapeCompoundMode", before)


def gltf_colours(note):
    for label, colours in (("no colour", None), ("one colour", [RED] * 6), ("two colours", [RED] * 3 + [BLUE] * 3)):
        label += note
        source = Scene()
        block, rod = source.doc.addObject("Part::Box", "Block"), source.doc.addObject("Part::Cylinder", "Rod")
        rod.Placement.Base = V(50, 0, 0)
        if colours:
            block.addProperty("App::PropertyColorList", "FileColours", "Import")
            block.FileColours = colours
        source.doc.recompute()
        path = str(folder / "part.glb")
        source.run("DOC.EXPORT.GLTF", must=True, path=path, overwrite=True)
        scene = Scene()
        scene.run("DOC.IMPORT.GLTF", must=True, path=path)
        bodies, head = scene.bodies(), "" if colours else "control: "
        check("%s%s: two bodies with their names" % (head, label), sorted(b.Label for b in bodies) == ["Block", "Rod"],
              [b.Label for b in bodies])
        body = next(b for b in bodies if b.Label == "Block")
        check("%s%s: the block is whole and in its place" % (head, label), len(body.Shape.Faces) >= 6
              and round(abs(body.Shape.Volume)) == 1000 and box_of(body.Shape) == [0.0, 0.0, 0.0, 10.0, 10.0, 10.0],
              "%d faces, volume %s, box %s" % (len(body.Shape.Faces), body.Shape.Volume, box_of(body.Shape)))
        if colours:
            kept = [tuple(round(v) for v in c[:3]) for c in getattr(body, "FileColours", ()) or ()]
            area = {c: round(sum(f.Area for f, k in zip(body.Shape.Faces, kept) if k == c)) for c in set(kept)}
            want = {(1, 0, 0): 600} if len(set(colours)) == 1 else {(1, 0, 0): 300, (0, 0, 1): 300}
            check("%s: the colours are on the faces" % label, area == want, area)


def gltf_meshes():
    """A primitive without a material, a mesh used twice, a mesh in pieces beside others in a group, .gltf with .bin."""
    from foamcad.publish.handlers import _edit_gltf  # noqa: PLC0415

    for name in ("mixed.glb", "mixed.gltf"):
        source = Scene()
        group = source.doc.addObject("App::Part", "Group")
        parts = [source.doc.addObject("Part::Box", n) for n in ("Block", "Plain", "Other")]
        for n, part in enumerate(parts):
            part.Placement.Base = V(50 * n, 0, 0)
            group.addObject(part)
        for part in (parts[0], parts[2]):
            part.addProperty("App::PropertyColorList", "FileColours", "Import")
            part.FileColours = [RED] * 3 + [BLUE] * 3
        source.doc.recompute()
        path = str(folder / name)
        source.run("DOC.EXPORT.GLTF", must=True, path=path, overwrite=True)

        def change(gltf):
            mesh = next(n for n, m in enumerate(gltf["meshes"]) if m["name"] == "Block")
            gltf["meshes"][mesh]["primitives"][5].pop("material", None)
            gltf["nodes"].append({"name": "Again", "mesh": mesh, "translation": [0, 0, 0.5]})
            gltf["scenes"][0]["nodes"].append(len(gltf["nodes"]) - 1)
            gltf["nodes"].append({"mesh": mesh, "translation": [0, 0, 1], "children": [len(gltf["nodes"]) + 1]})
            gltf["scenes"][0]["nodes"].append(len(gltf["nodes"]) - 1)
            gltf["nodes"].append({"name": "Kid", "mesh": mesh, "translation": [0, 0, 0.5]})

        _edit_gltf(path, change)
        before = Path(path).read_bytes()
        scene = Scene()
        result = scene.run("DOC.IMPORT.GLTF", path=path)
        bodies = scene.bodies()
        check("%s: six bodies of a mesh each, whole" % name, len(bodies) == 6 and all(
            len(b.Shape.Faces) == 6 and round(abs(b.Shape.Volume)) == 1000 for b in bodies),
            "%s %s" % (said(result)[:200], [(b.Label, len(b.Shape.Faces)) for b in bodies]))
        want = {"Again": 500, "Block": 0, "Block001": 1000, "Kid": 1500, "Other": 0, "Plain": 0}
        got = {b.Label: round(-b.Shape.BoundBox.YMin) for b in bodies}
        check("%s: each has the name of its node, the nameless one that of the mesh, in its place" % name, got == want, got)
        check("%s: the file is not touched" % name, Path(path).read_bytes() == before)
        blocks = [b for b in bodies if b.Label.startswith(("Block", "Again", "Kid"))]
        check("%s: red, blue and one grey face on all four" % name, len(blocks) == 4 and all(
            len({tuple(round(v, 1) for v in c[:3]) for c in b.FileColours}) == 3 for b in blocks),
            [list(getattr(b, "FileColours", ())) for b in blocks])


def gltf_places():
    """A .bin and a picture beside the file, odd paths, a missing part, another extension, no room; nothing stays."""
    import errno  # noqa: PLC0415
    import shutil  # noqa: PLC0415
    import tempfile  # noqa: PLC0415
    from unittest import mock  # noqa: PLC0415
    from urllib.parse import quote  # noqa: PLC0415

    from foamcad.prep import handlers  # noqa: PLC0415
    from foamcad.publish.handlers import _edit_gltf  # noqa: PLC0415

    def left():
        return [p.name for p in Path(tempfile.gettempdir()).glob("foamcad-gltf-*")]

    def picture(gltf):
        gltf["images"] = [{"uri": quote("Bild ü.png")}]
        gltf["textures"] = [{"source": 0}]
        gltf["materials"][0].setdefault("pbrMetallicRoughness", {})["baseColorTexture"] = {"index": 0}

    def one_primitive(gltf):
        gltf["buffers"][0]["uri"] = quote(gltf["buffers"][0]["uri"])
        del gltf["meshes"][0]["primitives"][1:]

    place = folder / "Größe mit Leerzeichen"
    place.mkdir()
    source = Scene()
    box = source.doc.addObject("Part::Box", "Block")
    box.addProperty("App::PropertyColorList", "FileColours", "Import")
    box.FileColours = [RED] * 3 + [BLUE] * 3
    source.doc.recompute()
    (place / "Bild ü.png").write_bytes(bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c49444154789c63f8cfc0000003010100c9fe92"
        "ef0000000049454e44ae426082"))
    for name in ("Teil ä.gltf", "Teil ä.glb"):
        source.run("DOC.EXPORT.GLTF", must=True, path=str(place / name), overwrite=True)
        _edit_gltf(str(place / name), picture)
        scene = Scene()
        result = scene.run("DOC.IMPORT.GLTF", path=str(place / name))
        check("%s with a picture: one body in two colours, no notice" % name, [b.Label for b in scene.bodies()] == ["Block"]
              and len(set(scene.bodies()[0].FileColours)) == 2 and len(result.warnings) == 2, said(result))
        with mock.patch.object(shutil, "copyfile", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            scene = Scene()
            result = scene.run("DOC.IMPORT.GLTF", path=str(place / name))
        check("%s, no room for the copy: imported, with a notice" % name, result.succeeded and scene.bodies()
              and "no room" in said(result), said(result))
    names = handlers._gltf_body_names
    with mock.patch.object(handlers, "_gltf_body_names", side_effect=lambda *a: [*names(*a), "One too many"]):
        scene = Scene()
        result = scene.run("DOC.IMPORT.GLTF", path=str(place / name))
    check("nodes that do not match: the name of the mesh, with a notice", [b.Label for b in scene.bodies()] == ["Block"]
          and "do not match" in said(result), said(result))
    other = place / "Teil.txt"
    shutil.copyfile(place / name, other)
    result = Scene().run("DOC.IMPORT.GLTF", path=str(other))
    check("control: another extension is refused", not result.succeeded and "expects .glb or .gltf" in said(result), said(result))
    _edit_gltf(str(place / "Teil ä.gltf"), one_primitive)
    scene = Scene()
    result = scene.run("DOC.IMPORT.GLTF", path=str(place / "Teil ä.gltf"))
    check("a .bin written with %20 and the like: imported", [b.Label for b in scene.bodies()] == ["Block"], said(result))
    for part in place.glob("*.bin"):
        part.unlink()
    result = Scene().run("DOC.IMPORT.GLTF", path=str(place / "Teil ä.gltf"))
    check("without its .bin: refused, the message has nothing of the copy", not result.succeeded
          and "marked" not in said(result), said(result))
    check("no temporary copy is left", not left(), left())


def drawing(*entities, tail=("0", "ENDSEC", "0", "EOF")):
    tags = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    return "\n".join(map(str, [*tags, *(t for e in entities for t in e), *tail])) + "\n"


def line(x1, y1, x2, y2):
    return ["0", "LINE", "8", "0", "10", x1, "20", y1, "11", x2, "21", y2]


SQUARE = (line(0, 0, 10, 0), line(10, 0, 10, 10), line(10, 10, 0, 10), line(0, 10, 0, 0))
RIGHT = sorted([(0, 0, 10, 0), (10, 0, 10, 10), (10, 10, 0, 10), (0, 10, 0, 0)])


def read(scene, text, operation="SKETCH.IMPORT.DXF", **options):
    path = folder / "drawing.dxf"
    path.write_text(text)
    return scene.run(operation, file=str(path), open_chains="model", **options)


def lines_of(scene):
    return sorted(tuple(round(v) for v in (g.StartPoint.x, g.StartPoint.y, g.EndPoint.x, g.EndPoint.y))
                  if hasattr(g, "StartPoint") else (type(g).__name__,)
                  for o in scene.doc.Objects if o.TypeId == "Sketcher::SketchObject" for g in o.Geometry)


def dxf():
    full = drawing(*SQUARE)
    scene = Scene()
    result = read(scene, full)
    check("control: the whole file: imported, no warning", result.succeeded and lines_of(scene) == RIGHT
          and not result.warnings, "%s, %s" % (said(result), lines_of(scene)))
    sketch = next(o for o in scene.doc.Objects if o.TypeId == "Sketcher::SketchObject")
    result = read(scene, drawing(*SQUARE[:3], line(0, 10, 0, 5)), "DOC.REIMPORT.DXF", target=sketch.Name)
    check("control: the update from a whole file", result.succeeded and lines_of(scene) != RIGHT, said(result))
    scene = Scene()
    result = read(scene, full.replace("0\nEOF\n", ""))
    check("only the EOF mark is missing: imported, with a warning", result.succeeded and lines_of(scene) == RIGHT
          and len(result.warnings) > 0, "%s, %s" % (said(result), lines_of(scene)))
    check("control: no warning about a whole file", not read(Scene(), full).warnings)
    scene = Scene()
    result = read(scene, drawing(*SQUARE, tail=("0", "EOF")))
    check("only the section end is missing: imported, with a warning", result.succeeded and lines_of(scene) == RIGHT
          and "ENDSEC" in str(result.warnings), "%s, %s" % (said(result), lines_of(scene)))
    for label, text in (("after the last line", full[:full.rindex("0\nENDSEC")]),
                        ("inside the third line", full[:full.index("LINE\n8\n0\n10\n10\n20\n10\n") + 20]),
                        ("in a number", drawing(*SQUARE[:2], tail=())[:-2])):
        scene = Scene()
        result = read(scene, text)
        check("cut off %s: refused, no sketch" % label, not result.succeeded and lines_of(scene) == [],
              "%s, %s" % (said(result), lines_of(scene)))
        scene = Scene()
        read(scene, full)
        sketch = next(o for o in scene.doc.Objects if o.TypeId == "Sketcher::SketchObject")
        result = read(scene, text, "DOC.REIMPORT.DXF", target=sketch.Name)
        check("cut off %s: the update is refused, the sketch stays" % label, not result.succeeded
              and lines_of(scene) == RIGHT, "%s, %s" % (said(result), lines_of(scene)))
    for label, entity in (("a line without its end", line(5, 5, 9, 9)[:-4]),
                          ("a circle without its radius", ["0", "CIRCLE", "8", "0", "10", 5, "20", 5])):
        scene = Scene()
        result = read(scene, drawing(*SQUARE, entity))
        check("%s: left out, and said" % label, result.succeeded and lines_of(scene) == RIGHT and len(result.warnings) > 0,
              "%s, %s" % (said(result), lines_of(scene)))


raise SystemExit(run_scenes("P38 L21D IMPORT", (gltf, gltf_meshes, gltf_places, dxf)))
