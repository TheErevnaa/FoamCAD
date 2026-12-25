"""BUG-233: an open CAD.SHELL on the Porsche body removes only the wall behind the opened face.

ET-02 read the removed volume as GProp volume (preciseVolume) of the closed shell minus
that of the open shell and found 4.5-27 x face area x thickness. On these skins that
difference is not a measurement: their cavity faces are offset surfaces, where the
adaptive integration is wrong (BUG-133), and plain Shape.Volume is wrong too, so the
difference of two ~5e7 mm^3 numbers carries an error larger than the removal itself.

This check measures the removal where it happens. By construction the open shell is the
closed shell cut by its ShellOpening, so the removed material is closed x opening. Its
volume (foamcad.cad.volume, NURBS-converted adaptive, cross-checked by a fine mesh) must be
the opened face's area x thickness within 1 %, and mid-wall points behind every other face
must still be in the wall. The ET-02 global numbers are printed for comparison.

Cases (env SHELL233_CASES, comma list; default "rear"): rear (inward 2 mm, plane), rear3
(the rear shell edited to 3 mm), roof (inward 2 mm, B-spline), arch (outward 2 mm,
cylinder) -- the ET-02 sample. The Plan copy of the model is copied first, never opened.
Run with build/release/bin/FoamCADCmd.exe on this file.
"""

from __future__ import annotations

import os
import random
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
from foamcad.cad.volume import mesh_volume, volume  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PORSCHE = Path(r"N:\FoamCAD\Plan\artifacts\porsche911-benchmark-20260930\scratch\pre_rb.FCStd")
TOL = 0.01  # the plan's 1 % -- never loosened
SAMPLES = int(os.environ.get("SHELL233_SAMPLES", "200"))
passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
    return bool(condition)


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
        return result
    return run


def wall_kept(closed, opened, body, index, t, inward, n):
    """(mid-wall points behind the other faces still in the open shell, of how many in the closed one)."""
    rng = random.Random(233)
    opened_face = Part.Compound([body.Faces[index - 1]])
    tris = []
    for k, f in enumerate(body.Faces, 1):
        if k == index:
            continue
        pts, tri = f.tessellate(5.0)
        tris += [((pts[b] - pts[a]).cross(pts[c] - pts[a]).Length, k, (pts[a] + pts[b] + pts[c]) * (1 / 3.0))
                 for a, b, c in tri]
    kept = total = 0
    while total < n:
        _, k, c = rng.choices(tris, [x[0] for x in tris])[0]
        f = body.Faces[k - 1]
        u, v = f.Surface.parameter(c)
        nrm = f.normalAt(u, v)
        if body.isInside(f.valueAt(u, v) + nrm * 0.01, 1e-7, True):
            nrm = nrm * -1.0
        q = f.valueAt(u, v) + nrm * ((-0.5 if inward else 0.5) * t)
        if opened_face.distToShape(Part.Vertex(q))[0] < 3 * t or not closed.isInside(q, 1e-6, True):
            continue
        total += 1
        kept += int(opened.isInside(q, 1e-6, True))
    return kept, total


def offset_area(core, face, t):
    """Area of the faces of `core` (the closed shell's offset body) lying one wall `t` from `face`:
    the far side of the wall behind it. At least two thirds of a face's interior samples must be
    t from `face` within 1 % (a sample near the rim sees the neighbouring wall's corner)."""
    total = 0.0
    target = Part.Compound([face])
    reach = face.BoundBox
    reach.enlarge(3 * t)
    for candidate in core.Faces:
        if not candidate.BoundBox.intersect(reach):
            continue
        points, tri = candidate.tessellate(max(candidate.BoundBox.DiagonalLength / 20.0, 1e-3))
        samples = [(points[a] + points[b] + points[c]) * (1 / 3.0) for a, b, c in tri[::max(1, len(tri) // 9)][:9]]
        samples = [candidate.valueAt(*candidate.Surface.parameter(p)) for p in samples]
        hits = sum(abs(target.distToShape(Part.Vertex(p))[0] - t) < 0.01 * t for p in samples)
        if samples and 3 * hits >= 2 * len(samples):
            print("[INFO]   offset face: %s, area %.6g, %d of %d samples one wall away"
                  % (candidate.Surface.TypeId, candidate.Area, hits, len(samples)), flush=True)
            total += candidate.Area
    return total


def measure(label, skin, body, index, t, inward):
    closed, opened = skin.Base.Shape, skin.Shape
    face = body.Faces[index - 1]
    literal = face.Area * t
    # The wall behind the face runs from the face to its offset t away; where the neighbouring
    # faces flare (the rear panel) or the face is curved, the offset face is larger or smaller than
    # the face, and the wall is the prismoid between them: t x the mean of the two areas.
    inner = offset_area((skin.Base.Tool if inward else skin.Base.Base).Shape, face, t)
    expected = t * (face.Area + inner) / 2.0
    started = time.perf_counter()
    removed = closed.common(skin.ShellOpening.Shape)
    v_removed, v_mesh = volume(removed), mesh_volume(removed, 1e-6)
    err = abs(v_removed - expected) / expected
    print("[INFO] %s: removed (closed x opening) %.6g mm^3 (mesh %.6g); face area %.6g, offset face area %.6g; "
          "face area x t %.6g (%+.3f %%), wall t x mean area %.6g (%+.3f %%) (%.0f s)"
          % (label, v_removed, v_mesh, face.Area, inner, literal, 100 * (v_removed - literal) / literal,
             expected, 100 * (v_removed - expected) / expected, time.perf_counter() - started), flush=True)
    check("%s: removed volume %.6g mm^3 is the wall behind the face, t x mean of face and offset-face area "
          "%.6g, within 1 %% (%.3f %%; mesh %.3f %%)"
          % (label, v_removed, expected, 100 * err, 100 * abs(v_mesh - expected) / expected),
          inner > 0 and err <= TOL and abs(v_mesh - expected) / expected <= TOL)
    precise = closed.copy().preciseVolume(1e-9)[0] - opened.copy().preciseVolume(1e-9)[0]
    print("[INFO] %s: ET-02's global measure, preciseVolume(closed) - preciseVolume(open) = %.6g mm^3 (%.1f x), "
          "Shape.Volume difference %.6g (%.1f x): not usable on offset-surface skins (BUG-133)"
          % (label, precise, precise / expected, closed.Volume - opened.Volume,
             (closed.Volume - opened.Volume) / expected), flush=True)
    kept, total = wall_kept(closed, opened, body, index, t, inward, SAMPLES)
    check("%s: every other wall stays (%d of %d mid-wall points behind other faces)" % (label, kept, total),
          kept == total)


def main():
    if not PORSCHE.exists():
        check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % PORSCHE, False)
        return 1
    cases = os.environ.get("SHELL233_CASES", "rear").split(",")
    folder = tempfile.mkdtemp(prefix="foamcad-bug233-")
    doc = FoamApp.openDocument(str(shutil.copy(PORSCHE, Path(folder) / PORSCHE.name)))
    try:
        run = facade_for(doc)
        body = doc.getObject("BODY_OML_Arched").Shape
        planes = [i for i, f in enumerate(body.Faces, 1) if f.Surface.TypeId == "Part::GeomPlane"]
        faces = {
            "rear": min(planes, key=lambda i: body.Faces[i - 1].CenterOfMass.x),
            "roof": max((i for i, f in enumerate(body.Faces, 1) if f.Surface.TypeId == "Part::GeomBSplineSurface"
                         and f.Area > 1e6 and f.CenterOfMass.z > 1000), key=lambda i: body.Faces[i - 1].Area),
            "arch": min((i for i, f in enumerate(body.Faces, 1) if f.Surface.TypeId == "Part::GeomCylinder"),
                        key=lambda i: (body.Faces[i - 1].CenterOfMass.x, body.Faces[i - 1].CenterOfMass.y)),
        }
        for case in ("rear", "roof", "arch"):
            if case not in cases and not (case == "rear" and "rear3" in cases):
                continue
            inward = case != "arch"
            name = "Skin233_" + case
            result = run("CAD.SHELL", base="BODY_OML_Arched", faces=[faces[case]], thickness=Quantity(2.0, "mm"),
                         inward=inward, name=name)
            label = "Porsche %s 2 mm, %s (face %d)" % ("inward" if inward else "outward", case, faces[case])
            if not check("%s: CAD.SHELL commits" % label, result.succeeded):
                continue
            skin = doc.getObject(name)
            if not check("%s: the closed-shell fallback made it" % label,
                         getattr(skin, "ShellOpening", None) is not None):
                continue
            if case in cases:
                measure(label, skin, body, faces[case], 2.0, inward)
            if case == "rear" and "rear3" in cases:
                edit = run("CAD.FEATURE.SET", object=name, property="ShellThickness", value=Quantity(3.0, "mm"))
                if check("%s: FEATURE.SET ShellThickness 3 mm commits" % label, edit.succeeded):
                    measure(label + " [edit 3 mm]", skin, body, faces[case], 3.0, inward)
    finally:
        FoamApp.closeDocument(doc.Name)
        shutil.rmtree(folder, True)
    print("BUG-233 OPEN SHELL REMOVED: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
