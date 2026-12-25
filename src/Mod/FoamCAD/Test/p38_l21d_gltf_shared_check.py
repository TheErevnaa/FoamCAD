# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 21d, F-9-22: the bodies of glTF nodes that share a mesh share its shape, and stay bodies of their own.

Headless; run through Distribution/run_checks.py.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from p38_l21d_scene import Scene, box_of, check, folder, run_scenes, said  # noqa: E402

import FoamApp  # noqa: E402

RED, GREEN, BLUE = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)


def gltf_shared():
    """F-9-22: nodes of one mesh share one shape. What is done to one body stays with it, and every export gives what
    it gives for bodies with a copy each."""
    from foamcad.publish.handlers import _edit_gltf  # noqa: PLC0415

    def four_nodes(gltf):
        node = next(n for n in gltf["nodes"] if "mesh" in n)
        gltf["nodes"] = [{"mesh": node["mesh"], "name": "N%d" % n, "translation": [n / 10, 0, 0],
                          "rotation": [0, 0, 2 ** -0.5, 2 ** -0.5] if n == 3 else [0, 0, 0, 1]} for n in range(4)]
        gltf["scenes"] = [{"nodes": [0, 1, 2, 3]}]

    def state(bodies):
        got = {}
        for body in bodies:
            shape, colours = body.Shape, [tuple(round(v, 1) for v in c[:3]) for c in getattr(body, "FileColours", ())]
            faces = shape.Faces
            colours = colours * len(faces) if len(colours) == 1 else colours
            got["%s, body %d" % (body.Label, sum(k.startswith(body.Label + ",") for k in got))] = (box_of(shape), round(abs(shape.Volume)), len(faces),
                               sorted((c, round(f.Area), round(f.CenterOfMass.x)) for f, c in zip(faces, colours)))
        return got

    for pieces in (1, 2):
        source = Scene()
        box = source.doc.addObject("Part::Box", "Block")
        box.Length, box.Width, box.Height = 10, 20, 30
        box.addProperty("App::PropertyColorList", "FileColours", "Import")
        box.FileColours = [RED] * 6 if pieces == 1 else [RED] * 3 + [BLUE] * 3
        source.doc.recompute()
        path = str(folder / "shared.gltf")
        source.run("DOC.EXPORT.GLTF", must=True, path=path, overwrite=True)
        _edit_gltf(path, four_nodes)
        for grouped in (False, True):
            note, ends = "%d pieces%s: " % (pieces, ", in a component" if grouped else ""), {}
            for shared in (False, True):
                scene = Scene()
                scene.run("DOC.IMPORT.GLTF", must=True, path=path)
                bodies = scene.bodies()
                if shared:
                    check(note + "four names, one shape", [b.Label for b in bodies] == ["N0", "N1", "N2", "N3"]
                          and all(b.Shape.isPartner(bodies[0].Shape) for b in bodies), [b.Label for b in bodies])
                    check(note + "each in its place", [box_of(b.Shape)[0] for b in bodies] == [0, 100, 200, 270],
                          [box_of(b.Shape) for b in bodies])
                else:
                    for body in bodies:
                        body.Shape = body.Shape.copy()
                if grouped:
                    part = scene.doc.addObject("App::Part", "Group")
                    part.addObjects(bodies)
                    scene.doc.recompute()
                before = state(bodies)
                out = {}
                out["colour"] = said(scene.run("CAD.APPEARANCE.SET", objects=[bodies[1].Name], color="#00ff00"))
                bodies[1].FileColours = [GREEN]
                out["faces"] = said(scene.run("CAD.APPEARANCE.SET", objects=[bodies[2].Name], faces=[1], color="#ffff00"))
                out["material"] = said(scene.run("CAD.MATERIAL.SET", objects=[bodies[0].Name], material="Copper"))
                out["scale"] = said(scene.run("CAD.SCALE", target=bodies[3].Name, factor=2.0))
                scene.doc.recompute()
                after = state([scene.doc.getObject(b.Name) for b in bodies])
                out["others"] = {k: before[k] == after[k] for k in before if not k.startswith("N1")}
                check(note + "a scaled, painted or recoloured body leaves the others alone", len(out["others"]) == 3
                      and all(out["others"].values()), out["others"])
                out["after"] = after
                saved = str(folder / ("kept%d%d%d.FCStd" % (pieces, grouped, shared)))
                scene.doc.saveCopy(saved)
                again = FoamApp.openDocument(saved)
                out["reopened"] = state([again.getObject(b.Name) for b in bodies])
                FoamApp.closeDocument(again.Name)
                for kind, ending in (("STEP", "step"), ("IGES", "igs"), ("GLTF", "glb"), ("BREP", "brep"), ("STL", "stl"),
                                     ("OBJ", "obj")):
                    model, undo = state(bodies[:3]), scene.doc.UndoCount
                    target = str(folder / ("out." + ending))
                    result = scene.run("DOC.EXPORT." + kind, path=target, overwrite=True)
                    back = Scene()
                    result2 = back.run("DOC.IMPORT." + kind, path=target)
                    check(note + kind + " leaves the bodies as they were", state(bodies[:3]) == model and all(
                        b.Shape.isPartner(bodies[0].Shape) for b in bodies[:3]) == shared and scene.doc.UndoCount == undo,
                        (scene.doc.UndoCount, undo))
                    out[kind] = (result.succeeded, state(back.bodies()) if result2.succeeded else said(result2))
                ends[shared] = out
            for key in ends[True]:
                a, b = ends[False][key], ends[True][key]
                check(note + key + " as with a copy each", a == b, "\n   copy   %.700s\n   shared %.700s" % (a, b))


raise SystemExit(run_scenes("P38 L21D GLTF SHARED", (gltf_shared,)))
