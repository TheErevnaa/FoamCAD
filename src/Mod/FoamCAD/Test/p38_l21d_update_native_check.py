# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 21d, F-9-9: Update from File reads the new file the way the old one was imported.

The part is a block 10 x 10 x 10 mm in its file, 12 high in the new one; the numbers are those times the scale of the
import. The lines named "control" are right without the cure. Headless; run through Distribution/run_checks.py.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from p38_l21d_scene import FoamApp, Scene, V, box_of, check, folder, run_scenes, said  # noqa: E402

import Import  # noqa: E402
import Part  # noqa: E402


def write(name, high=10, at=(0, 0, 0), second=None):
    """A STEP file with the block at *at*, and with a second one 5 x 5 x high at *second*."""
    shapes = [Part.makeBox(10, 10, high, V(*at))]
    if second:
        shapes.append(Part.makeBox(5, 5, high, V(*second)))
    path = str(folder / name)
    (Part.makeCompound(shapes) if second else shapes[0]).exportStep(path)
    return path


def named_file(high=10):
    """A STEP file whose top face carries the name of a region."""
    scene = Scene()
    body = scene.doc.addObject("Part::Feature", "Body")
    body.Shape = Part.makeBox(10, 10, high)
    top = next(i for i, f in enumerate(body.Shape.Faces, 1) if abs(f.CenterOfMass.z - high) < 1e-6)
    scene.run("SEM.SURFACE.CREATE", must=True, name="inlet", role="inlet", members=["Body.Face%d" % top])
    path = str(folder / "named.step")
    scene.run("DOC.EXPORT.STEP", must=True, path=path, overwrite=True)
    FoamApp.closeDocument(scene.doc.Name)
    return path


def bring(path, **options):
    scene = Scene()
    scene.run("DOC.IMPORT.STEP", must=True, path=path, **options)
    return scene, scene.bodies()


def update(scene, body, path, **options):
    return scene.run("DOC.REIMPORT.STEP", target=body.Name, path=path, **options)


def after(label, scene, body, path, want, **options):
    result = update(scene, body, path, **options)
    got = box_of(body.Shape)
    check(label, result.succeeded and got == want, "%s, box %s, want %s" % (said(result)[:200], got, want))


def one_body():
    for label, at, options, k in (
            ("control: no scale", (0, 0, 0), {}, 1), ("scale 25.4", (0, 0, 0), {"scale": 25.4}, 25.4),
            ("scale 2, flat", (0, 0, 0), {"scale": 2, "structure": False}, 2),
            ("scale 2, merged", (0, 0, 0), {"scale": 2, "merge": True}, 2),
            ("scale 2, block at x = 100", (100, 0, 0), {"scale": 2}, 2),
            ("scale 2, flat, block at x = 100", (100, 0, 0), {"scale": 2, "structure": False}, 2)):
        path = write("one.step", at=at)
        scene, (body,) = bring(path, **options)
        x = at[0]
        check("control: %s: size after the import" % label, box_of(body.Shape) == [
            round(k * v, 2) for v in (x, 0, 0, x + 10, 10, 10)], box_of(body.Shape))
        same = update(scene, body, path)
        check("%s: the unchanged file is nothing to update" % label, not same.succeeded
              and "nothing to update" in said(same), "%s, box %s" % (said(same)[:120], box_of(body.Shape)))
        if same.succeeded:
            scene, (body,) = bring(path, **options)
        for high in (12, 14):
            write("one.step", high, at)
            after("%s: block made %d high" % (label, high), scene, body, path,
                  [round(k * v, 2) for v in (x, 0, 0, x + 10, 10, high)])


def moved_body():
    for label, options, k in (("no scale", {}, 1), ("scale 2", {"scale": 2}, 2)):
        path = write("moved.step", at=(100, 0, 0))
        scene, (body,) = bring(path, **options)
        body.Placement = FoamApp.Placement(V(500, 0, 0), FoamApp.Rotation(V(0, 0, 1), 90)).multiply(body.Placement)
        scene.doc.recompute()
        old = box_of(body.Shape)
        same = update(scene, body, path)
        check("moved, %s: the unchanged file is nothing to update" % label, not same.succeeded, said(same)[:120])
        write("moved.step", 12, (100, 0, 0))
        after("%smoved, %s: stays in its place" % ("control: " if k == 1 else "", label), scene, body, path,
              old[:5] + [12.0 * k])


def part_moved_in_the_file():
    """The part itself stands elsewhere in the new file: the body goes with it and keeps its own move."""
    import Import  # noqa: PLC0415

    for k in (1, 2):
        source, path = Scene().doc, str(folder / "placed.step")
        group, box = source.addObject("App::Part", "Asm"), source.addObject("Part::Box", "A")
        group.addObject(box)
        group.Placement = FoamApp.Placement(V(0, 100, 0), FoamApp.Rotation(V(0, 0, 1), 90))

        def save(x, turn, long, box=box, source=source, group=group, path=path):
            box.Length, box.Placement = long, FoamApp.Placement(V(x, 0, 0), FoamApp.Rotation(V(1, 0, 0), turn))
            source.recompute()
            Import.export([group], path)

        def world(body):
            shape = body.Shape.copy()
            shape.Placement = body.getGlobalPlacement()
            return box_of(shape)

        save(20, 0, 10)
        scene, (body,) = bring(path, scale=k)
        for label, *how in (("moved", 60, 0, 10), ("turned", 60, 30, 10), ("moved and longer", 80, 30, 15)):
            save(*how)
            result, want = update(scene, body, path), world(bring(path, scale=k)[1][0])
            check("scale %d, the part %s in the file: as a new import" % (k, label), result.succeeded
                  and world(body) == want, "%s, box %s, want %s" % (said(result)[:120], world(body), want))
        body.Placement.Base += V(0, 0, 7)
        scene.doc.recompute()
        save(90, 30, 15)
        result, want = update(scene, body, path), world(bring(path, scale=k)[1][0])
        want[2], want[5] = round(want[2] + 7, 2), round(want[5] + 7, 2)
        check("scale %d, moved by hand and in the file: both" % k, result.succeeded and world(body) == want,
              "%s, box %s, want %s" % (said(result)[:120], world(body), want))


def two_bodies():
    for label, options, k in (("control: no scale", {}, 1), ("scale 2", {"scale": 2}, 2)):
        path = write("two.step", second=(100, 0, 0))
        scene, bodies = bring(path, **options)
        write("two.step", 12, second=(100, 0, 0))
        for number, (body, want) in enumerate(zip(bodies, ([0, 0, 0, 10, 10, 12], [100, 0, 0, 105, 5, 12])), 1):
            after("%s: body %d of two" % (label, number), scene, body, path, [float(k * v) for v in want], solid=number)


def used_body():
    """The body carries a cut and stands in a moved part."""
    path = write("used.step")
    scene, (body,) = bring(path, scale=2)
    doc = scene.doc
    group = doc.addObject("App::Part", "Group")
    tool, cut = doc.addObject("Part::Box", "Tool"), doc.addObject("Part::Cut", "Cut")
    tool.Length = tool.Width = tool.Height = 5
    for obj in (body, tool, cut):
        group.addObject(obj)
    cut.Base, cut.Tool = body, tool
    group.Placement.Base = V(1000, 0, 0)
    body.Label = "Renamed"
    doc.recompute()
    check("control: cut before the update", round(cut.Shape.Volume) == 8000 - 125, cut.Shape.Volume)
    write("used.step", 12)
    result = update(scene, body, path)
    check("scale 2: the cut on the body follows", result.succeeded and round(cut.Shape.Volume) == 9600 - 125
          and body.Label == "Renamed", "%s, volume %s, want 9475" % (said(result)[:120], cut.Shape.Volume))
    scene.run("DOC.HISTORY.UNDO")
    check("control: Undo gives the body back", round(cut.Shape.Volume) == 8000 - 125, cut.Shape.Volume)


def saved_before():
    """A document from before the scale was kept at the body: the import report has it."""
    for number, want in enumerate(([0.0, 0.0, 0.0, 20.0, 20.0, 24.0], [200.0, 0.0, 0.0, 210.0, 10.0, 24.0])):
        path = write("old.step", second=(100, 0, 0))
        scene, bodies = bring(path, scale=2)
        name = bodies[number].Name
        for body in bodies:
            if "ImportSettings" in body.PropertiesList:
                body.removeProperty("ImportSettings")
        saved = str(folder / ("old%d.foamcad" % number))
        scene.doc.saveAs(saved)
        FoamApp.closeDocument(scene.doc.Name)
        scene = Scene(FoamApp.openDocument(saved))
        write("old.step", 12, second=(100, 0, 0))
        after("saved before, scale 2: body %d" % (number + 1), scene, scene.doc.getObject(name), path, want,
              solid=number + 1)


def face_names():
    for label, options, move in (("control: in its place", {}, 0), ("moved", {}, 300),
                                 ("scale 2, moved", {"scale": 2}, 300)):
        path = named_file()
        scene, (body,) = bring(path, **options)
        names = list(getattr(body, "FileFaceNames", ()) or ())
        check("control: %s: the name comes with the import" % label, names.count("inlet") == 1, names)
        body.Placement.Base += V(move, 0, 0)
        scene.doc.recompute()
        named_file(12)
        result = update(scene, body, path)
        names = list(getattr(body, "FileFaceNames", ()) or ())
        at = [round(body.Shape.Faces[i].CenterOfMass.z / options.get("scale", 1), 2) for i, n in enumerate(names) if n]
        check("%s: the name is on the top face after the update" % label, result.succeeded and at == [12.0],
              "%s, names %s at %s" % (said(result)[:80], names, at))


def repeated_part():
    """One part used twice (the second time as a link): a scale of the import moves both."""
    for label, options, k in (("control: no scale", {}, 1), ("scale 2", {"scale": 2}, 2)):
        source = FoamApp.newDocument("Source")
        group, pin, link = (source.addObject(t, n) for t, n in (
            ("App::Part", "Asm"), ("Part::Feature", "Pin"), ("App::Link", "Pin2")))
        pin.Shape = Part.makeBox(10, 10, 10)
        pin.Placement.Base = V(100, 0, 0)
        link.LinkedObject = pin
        link.Placement.Base = V(300, 0, 0)
        group.addObjects([pin, link])
        source.recompute()
        path = str(folder / "twice.step")
        Import.export([group], path)
        scene, _ = bring(path, **options)
        at = sorted(box_of(Part.getShape(o))[0] for o in scene.doc.Objects
                    if o.TypeId in ("Part::Feature", "App::Link"))
        want = [100.0 * k, 300.0 * k]
        check("%s: a part used twice stands at both places" % label, at == want, "x %s, want %s" % (at, want))


def kept_with_the_body():
    path = write("kept.step")
    scene, (body,) = bring(path, scale=2)
    kept = json.loads(getattr(body, "ImportSettings", "") or "{}")
    check("the scale stands at the body", kept.get("scale") == 2, kept)
    write("kept.step", 12)
    after("a scale given with the update is used", scene, body, path, [0.0, 0.0, 0.0, 30.0, 30.0, 36.0], scale=3)
    write("kept.step", 14)
    after("and is the one of the next update", scene, body, path, [0.0, 0.0, 0.0, 30.0, 30.0, 42.0])


raise SystemExit(run_scenes("P38 L21D UPDATE", (one_body, moved_body, part_moved_in_the_file, two_bodies, used_body, saved_before, face_names,
                                                repeated_part, kept_with_the_body)))
