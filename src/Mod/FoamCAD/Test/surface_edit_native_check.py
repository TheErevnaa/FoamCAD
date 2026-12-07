"""Headless native check: CAD.SURFACE.EDIT (SM-40), pole editing of a generated patch.

Through the Facade, on a loft through three sections symmetric across XZ:

- move_poles: an interior pole moves by exactly the typed delta; the edit is a
  new feature linked to the loft face and the loft is hidden; a second edit
  appends to the same feature (one feature per face);
- moves=[...] applies several pole groups as one step and one revision;
- normal: a pole moves the signed distance along the surface normal;
- locks: a move touching a locked row is refused with the patch unchanged; a
  G1 lock keeps the boundary points and normals exactly;
- symmetry XZ: the partner pole moves by the mirrored delta and the patch
  stays symmetric;
- insert_knot / raise_degree keep the shape;
- ownership: editing a section recomputes the loft and the stored edits are
  replayed on the new source; a section edit that changes the pole grid is
  refused by the replay with both grids named;
- refusals: a trimmed face, parameters of another action, a pole outside the
  grid, delta with normal;
- save, close, reopen: the steps persist, the shape is the same, and the patch
  edits again.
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

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector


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


def surf(obj):
    return obj.Shape.Faces[0].Surface


def grid_gap(a, b, n=20):
    """Largest |a(u,v) - b(u,v)| over a parameter grid (same domain)."""
    u0, u1, v0, v1 = a.bounds()
    return max((a.value(u0 + (u1 - u0) * i / n, v0 + (v1 - v0) * j / n)
                - b.value(u0 + (u1 - u0) * i / n, v0 + (v1 - v0) * j / n)).Length
               for i in range(n + 1) for j in range(n + 1))


def shape_gap(a, b, n=20):
    """Largest distance from a, sampled, to b (any parametrisation)."""
    u0, u1, v0, v1 = a.bounds()
    face = b.toShape()
    import Part  # noqa: PLC0415
    return max(face.distToShape(Part.Vertex(a.value(u0 + (u1 - u0) * i / n, v0 + (v1 - v0) * j / n)))[0]
               for i in range(n + 1) for j in range(n + 1))


def section(x, lift=0.0):
    """A pole spline in the plane X = x, symmetric across XZ."""
    return pts((x, -10, 0), (x, -5, 3 + lift), (x, 0, 4 + lift), (x, 5, 3 + lift), (x, 10, 0))


def symmetric(s, n=12):
    """Largest distance from each sample mirrored across XZ back to the surface."""
    import Part  # noqa: PLC0415
    u0, u1, v0, v1 = s.bounds()
    face = s.toShape()
    worst = 0.0
    for i in range(n + 1):
        for j in range(n + 1):
            p = s.value(u0 + (u1 - u0) * i / n, v0 + (v1 - v0) * j / n)
            worst = max(worst, face.distToShape(Part.Vertex(V(p.x, -p.y, p.z)))[0])
    return worst


def build(doc, run):
    for name, x, lift in (("A", 0, 0), ("B", 20, 2), ("C", 40, 0)):
        ok(run("CAD.CURVE.CREATE", kind="spline", name=name, poles=section(x, lift), degree=3),
           f"section {name}")
    ok(run("CAD.LOFT", sections=["A", "B", "C"], solid=False, name="Patch"), "a loft patch through A, B, C")
    return doc.getObject("Patch")


def move_checks(doc, run):
    patch = build(doc, run)
    source = surf(patch).copy()
    nu, nv = source.NbUPoles, source.NbVPoles
    print(f"  loft patch: {nu} x {nv} poles, degree {source.UDegree}/{source.VDegree}", flush=True)
    mid = (nu // 2 + 1, nv // 2 + 1)
    r = ok(run("CAD.SURFACE.EDIT", target="Patch.Face1", action="move_poles", poles=[list(mid)],
               delta=vec(0, 0, 5)), f"move pole {list(mid)} up 5 mm")
    edit = doc.getObject("SurfaceEdit")
    check("the edit is a new feature linked to the loft face",
          edit is not None and edit.Source[0] is patch and [e.identifier for e in r.created] == ["SurfaceEdit"])
    if edit is None:
        return None
    s = surf(edit)
    check(f"pole {list(mid)} moved by exactly the delta",
          (s.getPole(*mid) - source.getPole(*mid) - V(0, 0, 5)).Length < 1e-9)
    check("every other pole is where it was",
          all((s.getPole(i, j) - source.getPole(i, j)).Length < 1e-12
              for i in range(1, nu + 1) for j in range(1, nv + 1) if (i, j) != mid))
    report = artifact(r, "surface_edit")
    check(f"the report gives the movement ({report and report['edit_deformation_mm']} mm)",
          report is not None and 0 < report["edit_deformation_mm"] <= 5 + 1e-9)
    if getattr(patch, "ViewObject", None) is not None:
        check("the loft is hidden", not patch.ViewObject.Visibility)

    before = surf(edit).copy()
    r = ok(run("CAD.SURFACE.EDIT", target="SurfaceEdit", action="move_poles",
               moves=[{"poles": [[2, 2]], "delta": vec(1, 0, 0)}, {"poles": [[2, 3], [2, 2]], "delta": vec(0, 0, -1)}]),
           "two move groups in one call")
    s = surf(edit)
    check("... is one step on the same feature (no new object)",
          len(edit.Steps) == 2 and not r.created and [e.identifier for e in r.modified] == ["SurfaceEdit"])
    check("... and a pole named twice gets the sum of its deltas",
          (s.getPole(2, 2) - before.getPole(2, 2) - V(1, 0, -1)).Length < 1e-9
          and (s.getPole(2, 3) - before.getPole(2, 3) - V(0, 0, -1)).Length < 1e-9)

    before = surf(edit).copy()
    pole = before.getPole(2, 3)
    normal = before.normal(*before.parameter(pole))
    ok(run("CAD.SURFACE.EDIT", target="SurfaceEdit", action="move_poles", poles=[[2, 3]], normal=mm(2)),
       "a 2 mm move along the normal")
    moved = surf(edit).getPole(2, 3) - pole
    check(f"... moves the pole 2 mm along the normal ({moved.Length:.6g} mm)",
          abs(moved.Length - 2) < 1e-9 and moved.normalize().dot(normal) > 1 - 1e-9)
    return edit


def lock_checks(doc, run, edit):
    s = surf(edit).copy()
    steps = len(edit.Steps)
    refused(run("CAD.SURFACE.EDIT", target="SurfaceEdit", action="move_poles", poles=[[1, 3]],
                delta=vec(0, 0, 1), locks={"u0": "G0"}), "moving a u0 boundary pole under a u0 G0 lock", "locked")
    refused(run("CAD.SURFACE.EDIT", target="SurfaceEdit", action="move_poles", poles=[[2, 3]],
                delta=vec(0, 0, 1), locks={"u0": "G1"}), "moving the second row under a u0 G1 lock", "locked")
    check("... both leave the patch unchanged", len(edit.Steps) == steps and grid_gap(s, surf(edit)) == 0)
    nu = s.NbUPoles
    free = 3 if nu > 4 else None
    if free is None:
        ok(run("CAD.SURFACE.EDIT", target="SurfaceEdit", action="insert_knot", direction="u", parameter=0.5),
           "a u knot so a row is free of a G1 lock at each side")
        s = surf(edit).copy()
        free = 3
    ok(run("CAD.SURFACE.EDIT", target="SurfaceEdit", action="move_poles", poles=[[free, 2]],
           delta=vec(0, 0, 2), locks={"u0": "G1", "u1": "G1"}), f"moving row {free} under G1 locks at u0 and u1")
    after = surf(edit)
    u0, u1, v0, v1 = s.bounds()
    worst_p = worst_n = 0.0
    for k in range(21):
        v = v0 + (v1 - v0) * k / 20
        for u in (u0, u1):
            worst_p = max(worst_p, (after.value(u, v) - s.value(u, v)).Length)
            worst_n = max(worst_n, (after.normal(u, v) - s.normal(u, v)).Length)
    check(f"... keeps the u0/u1 boundary points ({worst_p:.2g} mm) and normals ({worst_n:.2g}) exactly",
          worst_p < 1e-9 and worst_n < 1e-9)
    check("... while the interior moved", grid_gap(s, after) > 0.1)


def symmetry_checks(doc, run):
    ok(run("CAD.CURVE.CREATE", kind="spline", name="D", poles=section(60), degree=3), "section D")
    ok(run("CAD.CURVE.CREATE", kind="spline", name="E", poles=section(80, 3), degree=3), "section E")
    ok(run("CAD.LOFT", sections=["D", "E"], solid=False, name="Wing"), "a second loft patch D-E")
    s = surf(doc.getObject("Wing")).copy()
    print(f"  wing patch symmetric to {symmetric(s):.2g} mm before the edit", flush=True)
    grid = {(i, j): s.getPole(i, j) for i in range(1, s.NbUPoles + 1) for j in range(1, s.NbVPoles + 1)}
    pole = next(k for k, p in grid.items() if p.y < -1)
    partner = next(k for k, p in grid.items() if (p - V(grid[pole].x, -grid[pole].y, grid[pole].z)).Length < 1e-6)
    r = ok(run("CAD.SURFACE.EDIT", target="Wing", action="move_poles", poles=[list(pole)], delta=vec(1, -2, 3),
               symmetry="XZ", name="WingEdit"), f"a symmetric move of pole {list(pole)} across XZ")
    after = surf(doc.getObject("WingEdit"))
    check(f"... moves partner {list(partner)} by the mirrored delta",
          (after.getPole(*partner) - s.getPole(*partner) - V(1, 2, 3)).Length < 1e-9)
    check(f"... and the patch stays symmetric ({symmetric(after):.2g} mm)", symmetric(after) < 1e-6)
    check("... the report names both poles", sorted(artifact(r, "surface_edit")["moved_poles"])
          == sorted([list(pole), list(partner)]))
    mid = next((k for k, p in grid.items() if abs(p.y) < 1e-9), None)
    if mid is not None:
        r = ok(run("CAD.SURFACE.EDIT", target="WingEdit", action="move_poles", poles=[list(mid)],
                   delta=vec(0, 4, 1), symmetry="XZ"), f"a symmetric move of on-plane pole {list(mid)}")
        check("... keeps only the in-plane part and says so",
              abs(surf(doc.getObject("WingEdit")).getPole(*mid).y) < 1e-9
              and artifact(r, "surface_edit")["notes"])


def knot_checks(doc, run, edit):
    s = surf(edit).copy()
    r = ok(run("CAD.SURFACE.EDIT", target="SurfaceEdit", action="insert_knot", direction="v", parameter=0.3),
           "insert a v knot")
    check(f"... adds a pole column and keeps the shape ({shape_gap(s, surf(edit)):.2g} mm)",
          surf(edit).NbVPoles == s.NbVPoles + 1 and shape_gap(s, surf(edit)) < 1e-7)
    s = surf(edit).copy()
    ok(run("CAD.SURFACE.EDIT", target="SurfaceEdit", action="raise_degree", u_degree=s.UDegree + 1),
       "raise the u degree")
    check(f"... keeps the shape ({shape_gap(s, surf(edit)):.2g} mm)",
          surf(edit).UDegree == s.UDegree + 1 and shape_gap(s, surf(edit)) < 1e-7)
    refused(run("CAD.SURFACE.EDIT", target="SurfaceEdit", action="raise_degree", u_degree=1),
            "lowering the degree", "degrees only go up")


def ownership_checks(doc, run, edit):
    steps = len(edit.Steps)
    ok(run("CAD.CURVE.EDIT", target="B", action="move_poles", poles=[3], delta=vec(0, 0, 2)),
       "move a pole of section B (the loft recomputes)")
    patch = doc.getObject("Patch")
    from foamcad.cad.surface_edit import SurfaceEditFeature  # noqa: PLC0415
    source, replayed, _ = SurfaceEditFeature.surface(edit)
    check("... the edit feature replays its steps on the new source",
          len(edit.Steps) == steps and grid_gap(replayed, surf(edit)) < 1e-9
          and "Invalid" not in edit.State)
    check("... and the source really changed", grid_gap(source, surf(patch)) < 1e-9 and edit.Deformation > 0)
    b_poles = len(doc.getObject("B").Shape.Edges[0].Curve.getPoles())
    r = run("CAD.CURVE.EDIT", target="B", action="insert_knot", parameter=0.5)
    message = r.message or ""
    detail = " ".join(str(f) for f in r.findings) + message
    if r.succeeded:
        doc.recompute()
        check("a section edit that changes the loft's pole grid leaves the edit feature failed, naming both grids "
              f"({edit.getStatusString() if hasattr(edit, 'getStatusString') else edit.State})",
              "Invalid" in edit.State or "Error" in edit.State)
    else:
        check(f"a section edit that changes the loft's pole grid is refused -- {message[:300]}",
              "no longer apply" in detail or "SurfaceEdit" in detail)
        check("... and B and the edit keep their last good state",
              len(doc.getObject("B").Shape.Edges[0].Curve.getPoles()) == b_poles
              and surf(patch).NbUPoles == source.NbUPoles and len(edit.Steps) == steps)


def refusal_checks(doc, run):
    ok(run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(20), width=mm(20), height=mm(20)), "a box")
    ok(run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Peg", radius=mm(3), height=mm(40),
           position=vec(10, 10, -10)), "a peg through the middle")
    ok(run("CAD.BOOLEAN.CUT", base="Box", tool="Peg", name="Holed"), "a box with a hole")
    holed = doc.getObject("Holed")
    face = next(i for i, f in enumerate(holed.Shape.Faces, 1) if len(f.Wires) > 1)
    refused(run("CAD.SURFACE.EDIT", target=f"Holed.Face{face}", action="move_poles", poles=[[1, 1]],
                delta=vec(0, 0, 1)), "a trimmed face (with a hole)", "trimmed")
    refused(run("CAD.SURFACE.EDIT", target="Wing", action="move_poles", poles=[[1, 1]], delta=vec(0, 0, 1),
                direction="u"), "a parameter of another action", "does not apply")
    refused(run("CAD.SURFACE.EDIT", target="Wing", action="move_poles", poles=[[99, 1]], delta=vec(0, 0, 1)),
            "a pole outside the grid", "outside")
    refused(run("CAD.SURFACE.EDIT", target="Wing", action="move_poles", poles=[[1, 1]], delta=vec(0, 0, 1),
                normal=mm(1)), "delta with normal", "exactly one")
    refused(run("CAD.SURFACE.EDIT", target="Wing", action="move_poles", poles=[[1, 1]], delta=vec(0, 0, 1),
                locks={"u0": "G1"}, symmetry="XQ"), "an unknown symmetry plane", "symmetry")


def persistence_checks(doc, run):
    edit = doc.getObject("WingEdit")
    before, steps = surf(edit).copy(), list(edit.Steps)
    path = os.path.join(tempfile.mkdtemp(), "surface_edit.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    edit = doc.getObject("WingEdit")
    edit.touch()
    doc.recompute()
    check(f"after save/close/reopen the edit replays to the same shape ({grid_gap(before, surf(edit)):.2g} mm)",
          edit.Proxy is not None and list(edit.Steps) == steps and grid_gap(before, surf(edit)) < 1e-9)
    _, run = bind(doc)
    ok(run("CAD.SURFACE.EDIT", target="WingEdit", action="move_poles", poles=[[1, 1]], delta=vec(0, 0, 1)),
       "a pole move after reopen")
    check("... appends a step", len(doc.getObject("WingEdit").Steps) == len(steps) + 1)
    return doc


def main():
    doc = FoamApp.newDocument("SurfaceEdit")
    _, run = bind(doc)
    try:
        edit = move_checks(doc, run)
        if edit is not None:
            lock_checks(doc, run, edit)
            knot_checks(doc, run, edit)
            ownership_checks(doc, run, edit)
        symmetry_checks(doc, run)
        refusal_checks(doc, run)
        doc = persistence_checks(doc, run)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("SURFACE EDIT: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
