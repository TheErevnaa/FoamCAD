"""SM-60: CAD.SHELL on the benchmark lofted and fused bodies, with an editable thickness.

Run with build/release/bin/FoamCADCmd.exe on this file. Copies of the
airliner fuselage (nose loft + barrel + tail loft, ISSUE-31) and the Porsche
BODY_OML_Arched (two fused lofts minus four arches, ISSUE-35) are shelled
through the facade where OCCT's Part::Thickness fails:

- inward and outward, with planar and curved opened faces;
- the opened face's wall is gone and the other walls stay (point probes,
  since Shape.Volume of these skins is unreliable, ISSUE-35);
- CAD.FEATURE.SET ShellThickness rebuilds the closed shell and the opening;
- the thickness survives save and reopen and is still editable there;
- the Porsche body has a thin internal void (BUG-151): outward skins wall it
  as a separate solid, with a warning saying so; inward the core fills it;
- SM-25 CAD.SURFACE.THICKEN of the same faces as an alternative construction
  (recorded, not assumed to work).

Benchmark files are copied first; the Plan artifacts are never opened in place.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.cad.closed_shell import wall_point  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PLAN = Path(r"N:\FoamCAD\Plan\artifacts")
AIRLINER = PLAN / "airliner-benchmark-20260930" / "output" / "FoamCAD_Airliner_Benchmark.FCStd"
PORSCHE = PLAN / "porsche911-benchmark-20260930" / "scratch" / "pre_rb.FCStd"
passed = failed = 0
rows = []


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
    return bool(condition)


def open_copy(source, folder):
    return FoamApp.openDocument(str(shutil.copy(source, Path(folder) / source.name)))


def facade_for(doc):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)

    def run(operation, **params):
        started = time.perf_counter()
        result = facade.execute(Command(
            command_id=operation, actor=Actor.USER, source=Source.API,
            expected_revision=graph.head, idempotency_key=os.urandom(8).hex(), params=params))
        print("[INFO] %s %.1f s: %s" % (operation, time.perf_counter() - started, result.message), flush=True)
        for warning in result.warnings:
            print("[INFO]   warning: %s" % warning, flush=True)
        return result
    return run


def thickness_fails(shape, index, t, inward):
    """Whether OCCT's thick solid (Part::Thickness) fails or is invalid here."""
    try:
        made = shape.makeThickness([shape.Faces[index - 1]], -t if inward else t, 1e-7, False, False, 0, 0)
    except Exception as exc:  # noqa: BLE001
        return str(exc)
    return None if made.isValid() else "invalid result"


def probes(skin, body, opened, t, inward, kept):
    """(opened walls removed, kept walls present) by points half a wall behind each face."""
    gone = all(not skin.isInside(wall_point(body.Faces[i - 1], t, inward), 1e-6, True) for i in opened)
    stay = all(skin.isInside(wall_point(body.Faces[i - 1], t, inward), 1e-6, True) for i in kept)
    return gone, stay


def open_case(run, doc, label, base, index, t, inward, kept, edit_to):
    body = doc.getObject(base).Shape
    occt = thickness_fails(body, index, t, inward)
    check("%s: OCCT's Part::Thickness fails here (%s)" % (label, occt), occt is not None)
    name = "Skin_%s_%d_%s" % (base, index, "in" if inward else "out")
    started = time.perf_counter()
    result = run("CAD.SHELL", base=base, faces=[index], thickness=Quantity(t, "mm"), inward=inward, name=name)
    took = time.perf_counter() - started
    row = {"case": label, "body": base, "face": index, "surface": body.Faces[index - 1].Surface.TypeId,
           "thickness_mm": t, "inward": inward, "occt_thickness": occt, "seconds": round(took, 1),
           "committed": result.succeeded, "message": result.message}
    rows.append(row)
    if not check("%s: CAD.SHELL commits (%.1f s)" % (label, took), result.succeeded):
        return None
    evidence = next((a.payload for a in result.artifacts if a.kind == "open_shell_fallback"), {})
    row["method"] = evidence.get("method")
    skin = doc.getObject(name)
    shape = skin.Shape
    want = 1 + (0 if inward else voids(body))
    check("%s: valid, one solid plus one per internal void (valid %s, %d solids, want %d)"
          % (label, shape.isValid(), len(shape.Solids), want),
          shape.isValid() and len(shape.Solids) == want)
    gone, stay = probes(shape, body, [index], t, inward, kept)
    check("%s: the opened face's wall is gone and faces %s keep theirs" % (label, kept), gone and stay)
    check("%s: ShellThickness records %g mm" % (label, t), abs(skin.ShellThickness.Value - t) < 1e-9)
    row.update(valid=shape.isValid(), solids=len(shape.Solids), opened=gone, kept_walls=stay)
    if edit_to is None:
        return skin
    edit = run("CAD.FEATURE.SET", object=name, property="ShellThickness", value=Quantity(edit_to, "mm"))
    row["edit_to_mm"], row["edit_committed"] = edit_to, edit.succeeded
    if not check("%s: FEATURE.SET ShellThickness=%g commits" % (label, edit_to), edit.succeeded):
        return skin
    shape = skin.Shape
    opening = skin.ShellOpening
    follows = (abs(opening.Thickness.Value - edit_to) < 1e-9
               and abs(skin.Base.ShellThickness.Value - edit_to) < 1e-9
               and all(abs(abs(float(getattr(o.Value, "Value", o.Value))) - edit_to) < 1e-9
                       for o in skin.ShellOffsets))
    check("%s: the offsets, the closed shell and the opening follow the edit" % label, follows)
    gone, stay = probes(shape, body, [index], edit_to, inward, kept)
    deeper = all(shape.isInside(wall_point(body.Faces[i - 1], 2 * t + (edit_to - t) * 0.9, inward), 1e-6, True)
                 for i in kept) if edit_to > t else True
    check("%s: after the edit, valid, still open, and the kept walls reach the new depth (valid %s, %d solids, "
          "opened %s, kept %s, deeper %s)" % (label, shape.isValid(), len(shape.Solids), gone, stay, deeper),
          shape.isValid() and len(shape.Solids) == want and gone and stay and deeper)
    row.update(edit_valid=shape.isValid(), edit_opened=gone, edit_kept=stay, edit_deeper=deeper)
    return skin


def voids(body):
    """Internal voids of `body`: shells beyond one per solid (BUG-151)."""
    return len(body.Shells) - len(body.Solids)


def airliner(folder):
    doc = open_copy(AIRLINER, folder)
    try:
        run = facade_for(doc)
        fuselage = doc.getObject("Fuselage").Shape
        cap = next(i for i, f in enumerate(fuselage.Faces, 1)
                   if f.Surface.TypeId == "Part::GeomPlane" and f.normalAt(0, 0).x < -0.999)
        barrel = [i for i, f in enumerate(fuselage.Faces, 1) if f.Surface.TypeId == "Part::GeomCylinder"]
        top = max(barrel, key=lambda i: fuselage.Faces[i - 1].CenterOfMass.z)
        tail = max((i for i, f in enumerate(fuselage.Faces, 1) if f.Surface.TypeId == "Part::GeomBSplineSurface"),
                   key=lambda i: fuselage.Faces[i - 1].CenterOfMass.x)
        kept = [i for i in barrel if i != top][:2]
        open_case(run, doc, "airliner inward, nose cap (plane)", "Fuselage", cap, 0.1, True, kept, 0.15)
        open_case(run, doc, "airliner inward, top barrel panel (cylinder)", "Fuselage", top, 0.1, True, kept, None)
        open_case(run, doc, "airliner outward, tail panel (B-spline)", "Fuselage", tail, 0.1, False, kept, 0.15)

        # Persisted: the edited inward skin reopens with its thickness and edits again.
        path = Path(folder) / "air_shelled.FCStd"
        doc.saveAs(str(path))
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(str(path))
        name = "Skin_Fuselage_%d_in" % cap
        skin = doc.getObject(name)
        check("reopened: the nose-cap skin keeps ShellThickness 0.15 mm and its opening",
              skin is not None and abs(skin.ShellThickness.Value - 0.15) < 1e-9
              and skin.ShellOpening.Proxy is not None)
        run = facade_for(doc)
        edit = run("CAD.FEATURE.SET", object=name, property="ShellThickness", value=Quantity(0.12, "mm"))
        shape = doc.getObject(name).Shape
        gone, stay = probes(shape, fuselage, [cap], 0.12, True, kept)
        check("reopened: FEATURE.SET 0.12 mm commits, and the skin is valid and still open",
              edit.succeeded and shape.isValid() and gone and stay)
        rows.append({"case": "airliner reopen and edit", "committed": edit.succeeded, "valid": shape.isValid(),
                     "opened": gone, "kept_walls": stay})

        # SM-25 alternative: thicken every fuselage face but the cap, inward.
        source = doc.addObject("Part::Feature", "FuselageSkinFaces")
        source.Shape = Part.Shell([f for i, f in enumerate(fuselage.Faces, 1) if i != cap])
        doc.recompute()
        result = run("CAD.SURFACE.THICKEN", source=source.Name, thickness=Quantity(0.1, "mm"), side="reverse",
                     name="ThickenAlt")
        rows.append({"case": "SM-25 thicken alternative, airliner inward open nose", "committed": result.succeeded,
                     "message": result.message})
        print("[INFO] SM-25 THICKEN alternative on the fuselage: %s" % (
            "committed" if result.succeeded else "refused: " + result.message), flush=True)
    finally:
        FoamApp.closeDocument(doc.Name)


def porsche(folder):
    doc = open_copy(PORSCHE, folder)
    try:
        run = facade_for(doc)
        body = doc.getObject("BODY_OML_Arched").Shape
        planes = [i for i, f in enumerate(body.Faces, 1) if f.Surface.TypeId == "Part::GeomPlane"]
        rear = min(planes, key=lambda i: body.Faces[i - 1].CenterOfMass.x)
        side = [i for i in planes if abs(body.Faces[i - 1].CenterOfMass.y) > 500][:2]
        roof = max((i for i, f in enumerate(body.Faces, 1) if f.Surface.TypeId == "Part::GeomBSplineSurface"
                    and f.Area > 1e6 and f.CenterOfMass.z > 1000), key=lambda i: body.Faces[i - 1].Area)
        arch = min((i for i, f in enumerate(body.Faces, 1) if f.Surface.TypeId == "Part::GeomCylinder"),
                   key=lambda i: (body.Faces[i - 1].CenterOfMass.x, body.Faces[i - 1].CenterOfMass.y))
        open_case(run, doc, "Porsche inward, rear panel (plane)", "BODY_OML_Arched", rear, 2.0, True, side, 3.0)
        open_case(run, doc, "Porsche inward, roof (B-spline)", "BODY_OML_Arched", roof, 2.0, True, side, None)
        open_case(run, doc, "Porsche outward, wheel arch (cylinder)", "BODY_OML_Arched", arch, 2.0, False, side, None)

        # BUG-151: the body has an internal void, so the outward skin is two solids.
        result = run("CAD.SHELL", base="BODY_OML_Arched", thickness=Quantity(2.0, "mm"), inward=False,
                     name="SkinOut")
        skin = doc.getObject("SkinOut")
        ok = result.succeeded and skin is not None
        shape = skin.Shape if ok else None
        gone, stay = probes(shape, body, [], 2.0, False, side) if ok else (False, False)
        want = 1 + voids(body)
        single = ok and shape.isValid() and len(shape.Solids) == want
        warned = ok and any("internal void" in w for w in result.warnings)
        check("Porsche outward closed skin: valid, %d solids for %d void(s), walls outside every face, "
              "void warned (%s)" % (want, want - 1, result.message if not ok else
                                    "%d solids, walls %s, warned %s" % (len(shape.Solids), stay, warned)),
              single and stay and warned)
        flipped = {"%s(%s)" % (o.Name, o.Source.Name): float(getattr(o.Value, "Value", o.Value))
                   for o in (skin.ShellOffsets if ok else [])}
        print("[INFO] offsets and their signed values: %s" % flipped, flush=True)
        rows.append({"case": "Porsche outward closed (BUG-151)", "committed": result.succeeded,
                     "message": result.message, "solids_as_expected": single, "void_warned": warned, "walls": stay,
                     "flipped_offsets": flipped})

        source = doc.addObject("Part::Feature", "BodySkinFaces")
        source.Shape = Part.Shell([f for i, f in enumerate(body.Faces, 1) if i != rear])
        doc.recompute()
        result = run("CAD.SURFACE.THICKEN", source=source.Name, thickness=Quantity(2.0, "mm"), side="reverse",
                     name="ThickenAlt")
        rows.append({"case": "SM-25 thicken alternative, Porsche inward open rear", "committed": result.succeeded,
                     "message": result.message})
        print("[INFO] SM-25 THICKEN alternative on the Porsche body: %s" % (
            "committed" if result.succeeded else "refused: " + result.message), flush=True)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].endswith(".py") else None
    out = Path(os.environ.get("FOAMCAD_CHECK_OUTPUT", "")) if out is None and os.environ.get("FOAMCAD_CHECK_OUTPUT") else out
    folder = tempfile.mkdtemp(prefix="foamcad-sm60-")
    for source, runner in ((AIRLINER, airliner), (PORSCHE, porsche)):
        if not source.exists():
            check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % source, False)
            continue
        runner(folder)
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / "shell_benchmark.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print("SHELL BENCHMARK: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
