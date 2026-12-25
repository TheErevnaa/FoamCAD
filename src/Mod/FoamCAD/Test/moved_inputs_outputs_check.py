# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: the hidden stand-in of an input held in another part (F-21-1) is in nothing that leaves the
model: file exports, parts list, mass, interference, feature tree, solver geometry, saved configurations.

The model: a part or an assembly in a moved place holds the block A and a mirror image of it; the mirror face is on the block B in
another moved part. So there are three bodies, each 100 x 50 x 40 or 20 x 80 x 80, and one stand-in in the assembly.
See _moved_inputs.py.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/moved_inputs_outputs_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _moved_inputs as env  # noqa: E402
from _moved_inputs import FRAMES, FoamApp, Part, Session, add, box, check, mm, results, same, seen  # noqa: E402

BLOCK, WALL = box(), box(150, -20, -20, 20, 80, 80)
MIRRORED = box(200)  # about the plane x = 150
STEEL = 7850.0


def stand_ins(doc):
    return [o for o in doc.Objects if hasattr(o, "BoundInput")]


def clean(text, doc):
    """Neither the name nor the label of a stand-in is in `text`."""
    found = [text[max(0, text.find(n) - 90):text.find(n) + 60] for o in stand_ins(doc) for n in (o.Name, o.Label)
             if n in text]
    if found:
        print("  named: %r" % found, flush=True)
    return not found


def model(session, kind):
    doc = session.doc
    assembly = doc.addObject(kind, "Asm")
    if kind == "Assembly::AssemblyObject":
        assembly.newObject("Assembly::JointGroup", "Joints")
    block, wall = add(doc, "Block", BLOCK, FRAMES[0]), add(doc, "Wall", WALL, FRAMES[1])
    assembly.addObject(block)
    assembly.Placement = FRAMES[0]
    part = doc.addObject("App::Part", "WallPart")
    part.addObject(wall)
    part.Placement = FRAMES[1]
    doc.recompute()
    face = next(i for i, f in enumerate(WALL.Faces, 1) if abs(f.CenterOfMass.x - 150) < 1e-6)
    answer = session.run("CAD.MIRROR", base="Block", plane="Wall.Face%d" % face)
    made = results(session, answer)
    whole = MIRRORED.BoundBox
    got = seen(made[0]) if made else None
    check("the mirror image stands behind the other part's face, x 200..300",
          len(made) == 1 and abs(got[0] - whole.XMin) < 0.2 and abs(got[3] - whole.XMax) < 0.2, answer.message or got)
    hidden = stand_ins(doc)
    check("there is one stand-in, hidden, in the assembly", len(hidden) == 1 and not hidden[0].Visibility
          and hidden[0] in assembly.Group, [(o.Name, o.Visibility) for o in hidden])
    return made[0]


def solids_of(path):
    if path.suffix == ".stl":
        import Mesh

        return [[round(v, 1) + 0.0 for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]
                for b in (m.BoundBox for m in Mesh.Mesh(str(path)).getSeparateComponents())]
    shape = Part.Shape()
    shape.read(str(path))
    return [[round(v, 1) + 0.0 for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]
            for b in (s.BoundBox for s in shape.Solids)]


def exports(session, folder):
    doc = session.doc
    want = sorted([[0, 0, 0, 100, 50, 40], [150, -20, -20, 170, 60, 60], [200, 0, 0, 300, 50, 40]])
    for operation, name in (("DOC.EXPORT.STEP", "all.step"), ("DOC.EXPORT.IGES", "all.iges"),
                            ("DOC.EXPORT.BREP", "all.brep"), ("DOC.EXPORT.STL", "all.stl"),
                            ("DOC.EXPORT.OBJ", "all.obj"), ("DOC.EXPORT.PLY", "all.ply"),
                            ("DOC.EXPORT.GLTF", "all.glb"), ("DOC.EXPORT.3MF", "all.3mf"),
                            ("PUB.IFC_EXPORT", "all.ifc")):
        path = folder / name
        answer = session.run(operation, path=str(path))
        check("%s of the whole model runs" % operation, answer.succeeded, answer.message)
        if not answer.succeeded:
            continue
        said = "%s %s" % (answer.message, [a.payload for a in answer.artifacts])
        check("%s: the stand-in is not named in the file or the answer" % operation,
              clean(said, doc) and clean(path.read_bytes().decode("latin-1"), doc), said[:300])
        if path.suffix in (".step", ".brep", ".stl"):
            got = sorted(solids_of(path))
            check("%s: the three bodies, each once" % operation, len(got) == 3 and same(want, got), got)
    one = session.run("DOC.EXPORT.STEP", path=str(folder / "asm.step"), objects=["Asm"])
    got = sorted(solids_of(folder / "asm.step")) if one.succeeded else one.message
    check("DOC.EXPORT.STEP of the assembly alone: its two bodies", one.succeeded and len(got) == 2, got)


def assembly(session, _folder):
    doc = session.doc
    for operation, params in (("CAD.ASSEMBLY.BOM", {}), ("CAD.ASSEMBLY.MASS", {"density": STEEL}),
                              ("CAD.ASSEMBLY.INTERFERENCE", {})):
        answer = session.run(operation, assembly="Asm", **params)
        said = "%s %s" % (answer.message, [a.payload for a in answer.artifacts])
        check("%s: runs and does not name the stand-in" % operation, answer.succeeded and clean(said, doc), said[:400])
        print("  %s" % said[:700], flush=True)
        if operation == "CAD.ASSEMBLY.MASS" and answer.succeeded:
            payload = next(a.payload for a in answer.artifacts if isinstance(a.payload, dict) and any(
                "mass" in str(k) for k in a.payload))
            mass = next((v for k, v in payload.items() if "mass" in k and isinstance(v, (int, float))), None)
            check("the mass is that of two blocks, 3.14 kg", mass is not None and abs(mass - 3.14) < 0.01, payload)
    from foamcad.cad import assembly_configs

    check("a configuration does not hold the stand-in",
          not [o.Name for o in assembly_configs.scope(doc.Asm) if hasattr(o, "BoundInput")])


def used_up_or_not(session, folder):
    """A pattern along an edge of another part keeps both inputs; a fuse uses the other part's body up."""
    doc = session.doc
    answer = session.run("CAD.PATTERN.LINEAR", base="Block", axis="Wall.Edge1", spacing=mm(200), count=2)
    made = results(session, answer)
    check("a pattern along an edge of another part", len(made) == 1, answer.message)
    path = folder / "pattern.step"
    answer = session.run("DOC.EXPORT.STEP", path=str(path))
    got = solids_of(path) if answer.succeeded else []
    wall = seen(doc.Wall)[:6]
    check("the wall whose edge the pattern reads is in the file, once",
          sum(all(abs(a - b) < 0.2 for a, b in zip(g, wall)) for g in got) == 1, (answer.message, got))
    check("the pattern's copies are in the file", len(got) >= 3, got)
    answer = session.run("CAD.BOOLEAN.FUSE", base=made[0].Name, tool="Wall", name="All")
    if check("a fuse of it with the wall", answer.succeeded, answer.message):
        path = folder / "fused.step"
        answer = session.run("DOC.EXPORT.STEP", path=str(path))
        got = solids_of(path) if answer.succeeded else []
        check("the wall is in the file as a part of the fuse only, not once more by itself",
              sum(all(abs(a - b) < 0.2 for a, b in zip(g, wall)) for g in got) == 1 and len(got) == 4, (answer.message, got))


def tree(session, image):
    from foamcad.cad.browser import build as read_tree

    nodes = {n.name: n for n in read_tree(session.doc).nodes}
    hidden = [o.Name for o in stand_ins(session.doc)]
    check("the feature tree does not list the stand-in", not [n for n in hidden if n in nodes])
    check("the feature tree shows the real input under the mirror image",
          "Wall" in nodes[image.Name].children and not set(hidden) & set(nodes[image.Name].children),
          nodes[image.Name].children)


def solver(session, folder):
    out = folder / "cfd"
    out.mkdir()
    answer = session.run("PUB.CFD_GEOMETRY", output_dir=str(out), format="ascii")
    said = "%s %s" % (answer.message, [a.payload for a in answer.artifacts])
    files = " ".join("%s %s" % (p.name, p.read_text("latin-1") if p.stat().st_size < 5e6 else "")
                     for p in out.rglob("*") if p.is_file())
    check("the CFD geometry does not name the stand-in", clean(said + files, session.doc), said[:400])
    print("  %s" % said[:500], flush=True)


started = time.time()
env.watchdog()
from foamcad import publish  # noqa: E402
for _kind, _steps in (("App::Part", (exports, solver, used_up_or_not)), ("Assembly::AssemblyObject", (assembly, tree))):
    _session = Session()
    publish.register_all(_session.facade)
    try:
        with tempfile.TemporaryDirectory() as _folder:
            _image = model(_session, _kind)
            for _step in _steps:
                try:
                    _step(_session, _image if _step is tree else Path(_folder))
                except Exception as _exc:  # noqa: BLE001 - a crash is a FAIL line, not a silent stop
                    env.traceback.print_exc()
                    check("%s ran without an exception" % _step.__name__, False, _exc)
    finally:
        _session.close()
env.finish("moved_inputs_outputs_check", started)
