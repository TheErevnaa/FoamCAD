"""Headless native check: CAD.SURFACE.SYMMETRIC (SM-44), half model to a smooth whole.

Through the Facade:

- a half loft whose sections leave XZ obliquely: mirrored as it is, the
  centreline is a crease (SM-30 G1 fails), so mirroring alone is not smooth;
- SYMMETRIC at G2 solves both centreline seams, mirrors and sews in one
  feature (one created object, one revision); the seam between the halves
  measures G2; the result is mirror-symmetric; the half is untouched and hidden;
- live: editing a section of the half re-solves the centreline (still G2);
- G1 and G0 are honoured (G0 leaves the crease and says so);
- refusals preserve the document: locks the constraint must move, a
  max_deformation below the movement, solid on an open shell, a half across
  the plane, a half off the plane, a face on the plane, no plane;
- a closed half (loft square to XZ plus two planar caps) becomes one solid of
  twice the half's volume with no pole moved;
- save, close, reopen: the feature recomputes to the same shape.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import match  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector
OP = "CAD.SURFACE.SYMMETRIC"


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def vec(*c):
    return [mm(x) for x in c]


def pts(*points):
    return [vec(*p) for p in points]


def bind(doc):
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return facade, run


def ok(result, label):
    check(f"{label} succeeds" + ("" if result.succeeded else f" -- {result.message}"), result.succeeded)
    return result


def refused(result, label, fragment=""):
    good = (not result.succeeded) and fragment.lower() in (result.message or "").lower()
    check(f"{label} is refused" + (f" ({fragment!r})" if fragment else "") + f" -- {result.message}", good)


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def poles(obj):
    return [p for row in obj.Shape.Faces[0].Surface.getPoles() for p in row]


def same_poles(a, b):
    return len(a) == len(b) and all((p - q).Length < 1e-12 for p, q in zip(a, b))


def asymmetry(shape, n=8):
    """Largest distance from a sample of the shape, mirrored across XZ, back to the shape."""
    worst = 0.0
    for face in shape.Faces:
        u0, u1, v0, v1 = face.ParameterRange
        for i in range(n + 1):
            for j in range(n + 1):
                p = face.valueAt(u0 + (u1 - u0) * i / n, v0 + (v1 - v0) * j / n)
                worst = max(worst, shape.distToShape(Part.Vertex(V(p.x, -p.y, p.z)))[0])
    return worst


def oblique(x, lift=0.0):
    """Half a section in X = x: both ends on XZ, leaving it at about 27 degrees."""
    return pts((x, 0, 8 + lift), (x, 4, 10 + lift), (x, 8, lift), (x, 4, -10 + lift), (x, 0, -8 + lift))


def square(x):
    """Half a section in X = x leaving XZ square-on."""
    return pts((x, 0, 8), (x, 6, 8), (x, 8, 0), (x, 6, -8), (x, 0, -8))


def loft(run, name, sections):
    for section, poles_ in sections:
        ok(run("CAD.CURVE.CREATE", kind="spline", name=section, poles=poles_, degree=3), f"section {section}")
    ok(run("CAD.LOFT", sections=[s for s, _ in sections], solid=False, name=name), f"a half loft {name}")


def oblique_checks(doc, run):
    loft(run, "Patch", [("A", oblique(0)), ("B", oblique(20, 2)), ("C", oblique(40))])
    patch = doc.getObject("Patch")
    face = patch.Shape.Faces[0]
    raw = match.judge(face, face.mirror(V(0, 0, 0), V(0, 1, 0)))
    check(f"mirrored as it is, the centreline is a crease (achieved {raw['achieved']}, "
          f"{raw['max_angle_deg']:.3g} deg)", raw["g1"] == "fail")
    source = poles(patch)
    count = len(doc.Objects)
    r = ok(run(OP, half=["Patch"], plane="XZ"), "SYMMETRIC at G2 across XZ")
    sym = doc.getObject("Symmetric")
    report = artifact(r, "symmetric_report")
    check("one new feature", sym is not None and [e.identifier for e in r.created] == ["Symmetric"]
          and len(doc.Objects) == count + 1)
    if sym is None or report is None:
        return None
    seam = report["centreline_faces"][0]
    check(f"both centreline seams are solved ({seam['sides']}, {seam['poles_moved']} poles, "
          f"{seam['deformation_mm']:.4g} mm)", len(seam["sides"]) == 2 and seam["poles_moved"] > 0
          and 0 < seam["deformation_mm"] < 5)
    check(f"the report says G2 ({report['achieved']}) and the feature too ({sym.Achieved})",
          report["achieved"] == "G2" and sym.Achieved == "G2")
    faces = sym.Shape.Faces
    between = match.judge(faces[0], faces[1]) if len(faces) == 2 else None
    check(f"the sewn halves meet at G2 by an independent SM-30 check "
          f"({between and between['achieved']}, {between and between['max_angle_deg']:.3g} deg)",
          between is not None and between["achieved"] == "G2")
    check(f"one shell of two faces sharing the two centreline edges ({len(sym.Shape.Shells)} shell, "
          f"{report['sew']['free_edge_count']} free edges: the two section ends of each face)",
          len(sym.Shape.Shells) == 1 and len(faces) == 2 and report["sew"]["free_edge_count"] == 4)
    check(f"the result is mirror-symmetric ({asymmetry(sym.Shape):.2g} mm)", asymmetry(sym.Shape) < 1e-6)
    check("the half is untouched", same_poles(source, poles(patch)))
    if getattr(patch, "ViewObject", None) is not None:
        check("the half is hidden", not patch.ViewObject.Visibility)
    note = next((a.payload.get("note") for a in r.artifacts if a.kind == "symmetric_report"), "") or ""
    check(f"the open shell is an information note, not a warning ({note!r}; {r.warnings})",
          "open shell" in note and not any("open shell" in w for w in r.warnings))  # M7 D-B043-7

    before = sym.Shape.copy()
    ok(run("CAD.CURVE.EDIT", target="B", action="move_poles", poles=[3], delta=vec(0, 2, 0)),
       "move a pole of section B (live mirror)")
    check("the symmetric body follows the half",
          not sym.Shape.isPartner(before) and abs(sym.Shape.Area - before.Area) > 1e-3)
    faces = sym.Shape.Faces
    after = match.judge(faces[0], faces[1])
    check(f"... and the centreline is still G2 ({after['achieved']}, {sym.Achieved})",
          after["achieved"] == "G2" and sym.Achieved == "G2" and asymmetry(sym.Shape) < 1e-6)

    r = ok(run(OP, half=["Patch"], plane="XZ", continuity="G1", name="SymG1"), "SYMMETRIC at G1")
    check(f"... reaches at least G1 ({artifact(r, 'symmetric_report')['achieved']})",
          artifact(r, "symmetric_report")["achieved"] in ("G1", "G2"))
    r = ok(run(OP, half=["Patch"], plane="XZ", continuity="G0", name="SymG0"), "SYMMETRIC at G0")
    g0 = artifact(r, "symmetric_report")
    check(f"... G0 only closes the seam and leaves the crease ({g0['achieved']})", g0["achieved"] == "G0")
    return sym


def refusal_checks(doc, run):
    patch = doc.getObject("Patch")
    source, count = poles(patch), len(doc.Objects)
    refused(run(OP, half=["Patch"], plane="XZ", locks={"u0": "G0", "u1": "G0", "v0": "G0", "v1": "G0"}),
            "locks the centreline must move", "incompatible")
    refused(run(OP, half=["Patch"], plane="XZ", max_deformation=mm(0.001)),
            "a max_deformation below the movement", "max_deformation")
    refused(run(OP, half=["Patch"], plane="XZ", solid=True), "solid on an open shell", "cannot make a solid")
    refused(run(OP, half=["Patch"]), "no plane", "plane must be")
    check("... and leave the half and the document as they were",
          same_poles(source, poles(patch)) and len(doc.Objects) == count)

    loft(run, "Whole", [("W1", pts((60, -8, 0), (60, -4, 6), (60, 0, 8), (60, 4, 6), (60, 8, 0))),
                        ("W2", pts((80, -8, 0), (80, -4, 6), (80, 0, 8), (80, 4, 6), (80, 8, 0)))])
    refused(run(OP, half=["Whole"], plane="XZ"), "a half across the plane", "spans")
    loft(run, "Off", [("O1", pts((60, 5, 0), (60, 7, 5), (60, 11, 5), (60, 13, 0))),
                      ("O2", pts((80, 5, 0), (80, 7, 5), (80, 11, 5), (80, 13, 0)))])
    refused(run(OP, half=["Off"], plane="XZ"), "a half off the plane", "meets XZ")
    flat = doc.addObject("Part::Feature", "OnPlane")
    flat.Shape = Part.Face(Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 0, 5), V(0, 0, 0)]))
    doc.recompute()
    refused(run(OP, half=["Off", "OnPlane"], plane="XZ"), "a face on the plane", "lies on")


def solid_checks(doc, run):
    loft(run, "Body", [("D", square(100)), ("E", square(120)), ("F", square(140))])
    body = doc.getObject("Body")
    caps = []
    for name, x in (("CapD", 100), ("CapF", 140)):
        section = doc.getObject("D" if x == 100 else "F").Shape.Edges[0]
        cap = doc.addObject("Part::Feature", name)
        cap.Shape = Part.Face(Part.Wire([section, Part.makeLine(V(x, 0, -8), V(x, 0, 8))]))
        caps.append(cap)
    doc.recompute()
    half = Part.Solid(Part.Shell([body.Shape.Faces[0]] + [c.Shape.Faces[0] for c in caps])).Volume
    source = poles(body)
    r = ok(run(OP, half=["Body", "CapD", "CapF"], plane="XZ", solid=True, name="Closed"),
           "SYMMETRIC solid from a loft square to XZ and two planar caps")
    closed = doc.getObject("Closed")
    report = artifact(r, "symmetric_report")
    if closed is None or report is None:
        return
    vol = closed.Shape.Volume
    check(f"one valid solid of twice the half's volume ({vol:.6g} vs 2 x {abs(half):.6g} mm3)",
          len(closed.Shape.Solids) == 1 and closed.Shape.isValid() and abs(vol - 2 * abs(half)) < 1e-6 * vol)
    moved = [f["poles_moved"] for f in report["centreline_faces"]]
    check(f"a half already square to the plane moves no pole ({moved}) and the caps pass as they are",
          len(moved) == 3 and not any(moved) and report["achieved"] == "G2")
    check("the half is untouched", same_poles(source, poles(body)))


def persistence_checks(doc, run):
    sym = doc.getObject("Symmetric")
    before = sym.Shape.copy()
    path = os.path.join(tempfile.mkdtemp(), "symmetric.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    sym = doc.getObject("Symmetric")
    sym.touch()
    doc.recompute()
    check(f"after save/close/reopen the feature recomputes to the same shape "
          f"({abs(sym.Shape.Area - before.Area):.2g} mm2)",
          sym.Proxy is not None and sym.Achieved == "G2" and abs(sym.Shape.Area - before.Area) < 1e-9)
    return doc


def main():
    doc = FoamApp.newDocument("Symmetric")
    _, run = bind(doc)
    try:
        if oblique_checks(doc, run) is not None:
            refusal_checks(doc, run)
            solid_checks(doc, run)
            doc = persistence_checks(doc, run)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("SYMMETRIC: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
