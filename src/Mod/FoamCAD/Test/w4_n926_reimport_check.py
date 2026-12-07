# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-2: BUG-1884 reimport (STEP and DXF) and BUG-1883 Replace preview, headless facade.

Oracle (independent of the code under test): geometry built with Part primitives and written with OCCT / a hand
written DXF; a face split in two is the C3 definition of ambiguous; a preview must leave the document byte-identical;
a commit is exactly one undo step.
"""

from __future__ import annotations

import os
import tempfile
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
os.environ.setdefault("FOAMCAD_W4_N926_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_n926_reimport_check"))

import FoamApp  # noqa: E402
import Part  # noqa: E402

import w4_n926_lib as L  # noqa: E402
from foamcad.facade import ExecutionMode  # noqa: E402

J = L.Journey("reimport")
WORK = L.OUT / ("work-reimport-%s" % os.getpid())
WORK.mkdir(parents=True, exist_ok=True)
ROUTE = "headless facade (PREVIEW_ONLY / EXECUTE)"
V = FoamApp.Vector


def artifact(result, kind):
    for a in result.artifacts:
        if a.kind == kind:
            return a.payload
    return {}


def run(f, op, mode=None, **params):
    return L.execute(f, op, mode=mode, **params)


def must(f, op, **params):
    r = run(f, op, **params)
    if not r.succeeded:
        raise AssertionError("%s: %s: %s" % (op, r.status.value, r.message))
    return r


def snapshot(doc):
    return sorted((o.Name, o.TypeId, round(o.Shape.Volume, 6) if hasattr(o, "Shape") and not o.Shape.isNull() else 0.0,
                   len(o.Shape.Faces) if hasattr(o, "Shape") and not o.Shape.isNull() else 0,
                   bool(getattr(o, "Suppressed", False))) for o in doc.Objects)


def dxf_text(lines, extra=()):
    """R12 DXF, millimetres, from (x0, y0, x1, y1) line tuples."""
    out = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    for x0, y0, x1, y1 in lines:
        out += ["0", "LINE", "8", "0", "10", repr(float(x0)), "20", repr(float(y0)), "30", "0.0",
                "11", repr(float(x1)), "21", repr(float(y1)), "31", "0.0"]
    out += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------------------------------- STEP reimport + mate
def part_step():
    step = "R1 STEP reimport + mate"
    doc = FoamApp.newDocument("H2Step")
    f = L.facade_for(doc)
    for name in ("Base", "Old"):
        o = doc.addObject("Part::Box", name)
        o.Length = o.Width = o.Height = 10
    doc.recompute()
    asm = must(f, "CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier
    must(f, "CAD.ASSEMBLY.INSERT", assembly=asm, source="Base", name="RA")
    # the imported part: a plain Part::Feature read from a STEP file, as DOC.IMPORT.STEP makes it
    v1 = WORK / "rb_v1.step"
    v2 = WORK / "rb_v2.step"
    Part.makeBox(10, 10, 10).exportStep(str(v1))
    split = Part.makeBox(10, 4, 10).fuse(Part.makeBox(10, 6, 10, V(0, 4, 0))).Solids[0]
    split.exportStep(str(v2))
    imp = must(f, "DOC.IMPORT.STEP", path=str(v1))
    part = (artifact(imp, "import_report").get("objects") or [None])[0]
    J.check(step, ROUTE, "setup: v1 imports as one Part::Feature", part is not None and
            doc.getObject(part).TypeId == "Part::Feature", str(part))
    obj = doc.getObject(part)
    must(f, "CAD.ASSEMBLY.INSERT", assembly=asm, source=part, name="RB")
    rb = doc.getObject("RB")
    rb.Placement = FoamApp.Placement(V(40, 0, 0), FoamApp.Rotation())
    must(f, "CAD.ASSEMBLY.GROUND", assembly=asm, target="RA")
    must(f, "CAD.ASSEMBLY.MATE.CREATE", assembly=asm, reference1="RA.Face2", reference2="RB.Face1")
    joints = [o for o in doc.Objects if getattr(o, "JointType", None) is not None]
    J.check(step, ROUTE, "setup: one active mate on the imported part", len(joints) == 1 and not joints[0].Suppressed)

    before = snapshot(doc)
    undo0 = doc.UndoCount
    pr = run(f, "DOC.REIMPORT.STEP", mode=ExecutionMode.PREVIEW_ONLY, target=part, path=str(v2))
    rep = {}
    for a in pr.artifacts:
        if a.kind == "preview_metrics":
            pass
        if a.kind == "reimport_report":
            rep = a.payload
    J.check(step, ROUTE, "PREVIEW_ONLY changes nothing (objects, volumes, faces, mate state, undo depth)",
            snapshot(doc) == before and doc.UndoCount == undo0 and not joints[0].Suppressed,
            "status=%s %s" % (pr.status, pr.message[:120]))
    mates = rep.get("mates", [])
    amb = [m for m in mates if m["status"] == "ambiguous"]
    J.check(step, ROUTE, "PREVIEW lists the mate as ambiguous with >= 2 candidate faces (face split in two)",
            bool(amb) and len(amb[0]["candidates"]) >= 2, "mates=%s summary=%s" % (mates, rep.get("summary")))

    cr = run(f, "DOC.REIMPORT.STEP", target=part, path=str(v2))
    J.check(step, ROUTE, "commit succeeds", cr.succeeded, cr.message[:200])
    J.check(step, ROUTE, "commit suspends the ambiguous mate (never guessed) and the shape now has the split face",
            all(j.Suppressed for j in joints) and len(obj.Shape.Faces) == 10,
            "faces=%d suppressed=%s warnings=%s" % (len(obj.Shape.Faces), [j.Suppressed for j in joints], list(cr.warnings)))
    J.check(step, ROUTE, "commit is exactly one undo step", doc.UndoCount == undo0 + 1, "%d -> %d" % (undo0, doc.UndoCount))
    u = run(f, "DOC.HISTORY.UNDO")
    J.check(step, ROUTE, "undo restores shape and active mate", u.succeeded and snapshot(doc) == before, u.message[:160])

    # unchanged file is refused with a named reason, nothing changes
    rr = run(f, "DOC.REIMPORT.STEP", target=part, path=str(v1))
    J.check(step, ROUTE, "a file with the same geometry is refused (nothing to update)", not rr.succeeded
            and "nothing to update" in rr.message and snapshot(doc) == before, rr.message[:160])
    # refuse policy: ambiguous association -> refused, document unchanged
    rf = run(f, "DOC.REIMPORT.STEP", target=part, path=str(v2), unmapped="refuse")
    J.check(step, ROUTE, "policy refuse: ambiguous mate refuses the update and changes nothing", not rf.succeeded
            and snapshot(doc) == before, rf.message[:200])
    # non-imported target
    rn = run(f, "DOC.REIMPORT.STEP", target="Base", path=str(v2))
    J.check(step, ROUTE, "a Part::Box target is refused with the reason", not rn.succeeded and "not an imported solid" in rn.message,
            rn.message[:160])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------------------------------- dimensions
def part_dimension():
    step = "R2 drawing dimension"
    doc = FoamApp.newDocument("H2Dim")
    f = L.facade_for(doc)
    v1, v2, v3 = WORK / "d1.step", WORK / "d2.step", WORK / "d3.step"
    Part.makeBox(100, 50, 20).exportStep(str(v1))
    Part.makeBox(140, 50, 20).exportStep(str(v2))          # same edge, stretched along its own line -> moved
    Part.makeCylinder(10, 20).exportStep(str(v3))          # the box is gone -> lost
    part = artifact(must(f, "DOC.IMPORT.STEP", path=str(v1)), "import_report")["objects"][0]
    obj = doc.getObject(part)
    sheet = artifact(must(f, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape"), "drawing_sheet")["sheet"]
    must(f, "DRAWING.VIEW.BASE", sheet=sheet, source=part, direction="front", name="Front")
    edge = None
    for i, e in enumerate(obj.Shape.Edges, 1):
        d = e.Vertexes[-1].Point - e.Vertexes[0].Point
        if abs(abs(d.x) - 100) < 1e-6 and abs(d.y) < 1e-6 and abs(d.z) < 1e-6 and abs(e.CenterOfMass.y) < 1e-6 \
                and abs(e.CenterOfMass.z) < 1e-6:
            edge = "Edge%d" % i
            break
    must(f, "DRAWING.DIMENSION", view="Front", edge=part + "." + edge, name="Dim")
    dim = doc.getObject("Dim")
    pr = run(f, "DOC.REIMPORT.STEP", mode=ExecutionMode.PREVIEW_ONLY, target=part, path=str(v2))
    rows = artifact(pr, "reimport_report").get("dimensions", [])
    J.check(step, ROUTE, "PREVIEW reports the stretched edge's dimension as moved (follows an edge of the new part)",
            bool(rows) and rows[0]["status"] == "moved" and str(rows[0].get("to", "")).startswith("Edge"), str(rows))
    J.check(step, ROUTE, "PREVIEW left the dimension untouched", dim.FcStatus == "ok", dim.FcStatus)
    cr = run(f, "DOC.REIMPORT.STEP", target=part, path=str(v2))
    J.check(step, ROUTE, "commit succeeds and the dimension follows: status ok, now reads 140 mm", cr.succeeded
            and dim.FcStatus == "ok" and "140" in dim.getText(), "%s %s %s" % (cr.message[:120], dim.FcStatus, dim.getText()))
    c2 = run(f, "DOC.REIMPORT.STEP", target=part, path=str(v3))
    rows = artifact(c2, "reimport_report").get("dimensions", [])
    J.check(step, ROUTE, "a removed edge: the dimension is reported lost and flagged, never re-attached",
            c2.succeeded and rows and rows[0]["status"] in ("lost", "ambiguous") and dim.FcStatus != "ok",
            "%s status=%s rows=%s" % (c2.message[:100], dim.FcStatus, rows))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------------------------------- DXF
def part_dxf():
    step = "R3 DXF reimport"
    doc = FoamApp.newDocument("H2Dxf")
    f = L.facade_for(doc)
    a = WORK / "plate_a.dxf"
    b = WORK / "plate_b.dxf"
    c = WORK / "plate_c.dxf"
    sq = [(0, 0, 100, 0), (100, 0, 100, 50), (100, 50, 0, 50), (0, 50, 0, 0)]
    a.write_text(dxf_text(sq), encoding="ascii")
    # b: the right-hand side moved from x=100 to x=120, the top and bottom edges follow; left edge unchanged
    b.write_text(dxf_text([(0, 0, 120, 0), (120, 0, 120, 50), (120, 50, 0, 50), (0, 50, 0, 0)]), encoding="ascii")
    # c: the left edge deleted
    c.write_text(dxf_text(sq[:3]), encoding="ascii")
    r = must(f, "SKETCH.IMPORT.DXF", file=str(a), name="Plate")
    sk = doc.getObject("Plate") or doc.getObject(r.created[0].identifier)
    J.check(step, ROUTE, "setup: the DXF imports as a 4-line sketch", sk is not None and sk.GeometryCount == 4,
            str(getattr(sk, "GeometryCount", None)))
    same = run(f, "DOC.REIMPORT.DXF", target=sk.Name, file=str(a))
    J.check(step, ROUTE, "the unchanged file is refused with a named reason", not same.succeeded
            and "nothing to update" in same.message, same.message[:160])
    import Sketcher
    sk.addConstraint(Sketcher.Constraint("Horizontal", 0))
    doc.recompute()
    n_con = len(sk.Constraints)
    before_geo = [(g.StartPoint.x, g.StartPoint.y, g.EndPoint.x, g.EndPoint.y) for g in sk.Geometry]
    undo0 = doc.UndoCount
    pr = run(f, "DOC.REIMPORT.DXF", mode=ExecutionMode.PREVIEW_ONLY, target=sk.Name, file=str(b))
    rep = artifact(pr, "reimport_report")
    after_geo = [(g.StartPoint.x, g.StartPoint.y, g.EndPoint.x, g.EndPoint.y) for g in sk.Geometry]
    J.check(step, ROUTE, "PREVIEW changes nothing (geometry, constraints, undo depth)", after_geo == before_geo
            and len(sk.Constraints) == n_con and doc.UndoCount == undo0, "status=%s %s" % (pr.status, pr.message[:120]))
    kinds = {r_["status"] for r_ in rep.get("geometry", [])}
    J.check(step, ROUTE, "PREVIEW classifies the entities (left edge kept; moved or ambiguous ones are named)",
            "kept" in kinds and len(rep.get("geometry", [])) == 4, "summary=%s geometry=%s" % (rep.get("summary"), rep.get("geometry")))
    cr = run(f, "DOC.REIMPORT.DXF", target=sk.Name, file=str(b))
    xs = sorted(max(g.StartPoint.x, g.EndPoint.x) for g in sk.Geometry)
    J.check(step, ROUTE, "commit succeeds; the sketch now spans x 0..120", cr.succeeded and abs(xs[-1] - 120.0) < 1e-6,
            "%s xs=%s" % (cr.message[:120], xs))
    J.check(step, ROUTE, "commit is exactly one undo step", doc.UndoCount == undo0 + 1, "%d -> %d" % (undo0, doc.UndoCount))
    u = run(f, "DOC.HISTORY.UNDO")
    back = [(g.StartPoint.x, g.StartPoint.y, g.EndPoint.x, g.EndPoint.y) for g in sk.Geometry]
    J.check(step, ROUTE, "undo restores the old geometry and constraints", u.succeeded and back == before_geo
            and len(sk.Constraints) == n_con, u.message[:160])
    lost = run(f, "DOC.REIMPORT.DXF", mode=ExecutionMode.PREVIEW_ONLY, target=sk.Name, file=str(c))
    rep = artifact(lost, "reimport_report")
    J.check(step, ROUTE, "a deleted edge is reported lost in the preview", rep.get("summary", {}).get("lost", 0) >= 1,
            "summary=%s" % rep.get("summary"))
    rf = run(f, "DOC.REIMPORT.DXF", target=sk.Name, file=str(c), unmapped="refuse")
    after = [(g.StartPoint.x, g.StartPoint.y, g.EndPoint.x, g.EndPoint.y) for g in sk.Geometry]
    J.check(step, ROUTE, "policy refuse: a lost entity refuses the update, sketch unchanged", not rf.succeeded and after == before_geo,
            rf.message[:200])
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------------------------------- Replace preview (BUG-1883)
def part_replace():
    step = "R4 Replace preview"
    doc = FoamApp.newDocument("H2Rep")
    f = L.facade_for(doc)
    for name in ("Base", "Old"):
        o = doc.addObject("Part::Box", name)
        o.Length = o.Width = o.Height = 10
    sp = doc.addObject("Part::Feature", "SplitNew")
    sp.Shape = Part.makeBox(10, 4, 10).fuse(Part.makeBox(10, 6, 10, V(0, 4, 0))).Solids[0]
    doc.recompute()
    asm = must(f, "CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier
    must(f, "CAD.ASSEMBLY.INSERT", assembly=asm, source="Base", name="RA")
    must(f, "CAD.ASSEMBLY.INSERT", assembly=asm, source="Old", name="RB")
    doc.getObject("RB").Placement = FoamApp.Placement(V(40, 0, 0), FoamApp.Rotation())
    must(f, "CAD.ASSEMBLY.GROUND", assembly=asm, target="RA")
    must(f, "CAD.ASSEMBLY.MATE.CREATE", assembly=asm, reference1="RA.Face2", reference2="RB.Face1")
    joints = [o for o in doc.Objects if getattr(o, "JointType", None) is not None]
    before = snapshot(doc)
    undo0 = doc.UndoCount
    pr = run(f, "CAD.ASSEMBLY.REPLACE", mode=ExecutionMode.PREVIEW_ONLY, assembly=asm, target="RB", source="SplitNew")
    pay = {}
    for a in pr.artifacts:
        if isinstance(a.payload, dict):
            pay.update(a.payload)
    J.check(step, ROUTE, "PREVIEW_ONLY is not CANCELLED: it reports the association change", pr.status.value != "cancelled",
            "status=%s artifacts=%s" % (pr.status, [a.kind for a in pr.artifacts]))
    J.check(step, ROUTE, "PREVIEW changes nothing (link, mate, objects, undo depth)", snapshot(doc) == before
            and doc.getObject("RB").LinkedObject.Name == "Old" and doc.UndoCount == undo0 and not joints[0].Suppressed)
    amb = pay.get("ambiguous") or []
    J.check(step, ROUTE, "PREVIEW lists the ambiguous mate with >= 2 candidates before commit",
            bool(amb) and len(amb[0].get("candidates", [])) >= 2, "payload=%s" % {k: pay.get(k) for k in ("kept", "remapped", "unmapped", "ambiguous")})
    cr = run(f, "CAD.ASSEMBLY.REPLACE", assembly=asm, target="RB", source="SplitNew")
    cpay = artifact(cr, "assembly_operation")
    J.check(step, ROUTE, "the commit produces the same ambiguous list the preview showed",
            cr.succeeded and [m.get("candidates") for m in cpay.get("ambiguous", [])] == [m.get("candidates") for m in amb]
            and all(j.Suppressed for j in joints), cr.message[:160])
    FoamApp.closeDocument(doc.Name)


def main():
    print("H-2 reimport + replace preview, work folder %s" % WORK, flush=True)
    for label, fn in (("R1", part_step), ("R2", part_dimension), ("R3", part_dxf), ("R4", part_replace)):
        try:
            fn()
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            J.check("section " + label, ROUTE, "ran to the end without raising", False, traceback.format_exc()[-400:])
    J.save()
    asserted = sum(1 for r in J.rows if r.get("result") in ("pass", "fail"))
    print("RESULT: %d assertions, %d failed" % (asserted, len(J.failed)), flush=True)
    return 1 if J.failed or asserted == 0 else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
