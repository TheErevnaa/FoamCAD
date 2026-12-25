# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2D.4: the commands pinned in `scheduler.CHANGESET_GAPS` give the same model on a worker as in process.

Each case runs twice: in process (a plain facade) and routed through a real worker pool (the pin lifted for this
check only). Runs under FoamCADCmd:  FoamCADCmd.exe Test/changeset_gaps_check.py

BUG-2458 gate: every in-process run is watched (`changeset_canon.WriteWatch`); a property a facade op writes that
its change set would not carry (journal miss or persistence filter) fails the check, so a new gap is found here
rather than as a wrong master after routing. The Flexible case also checks Rigid through undo and save/reopen.
"""
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import WriteWatch, check, finish  # noqa: E402
from sched_pool_support import Rig, mm  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402
import _autoprep_fixture as fx  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import quality_report as qr  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.sched import scheduler, state_mirror  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.semantic.ids import SemanticId  # noqa: E402

V = FoamApp.Vector
GAPS = getattr(scheduler, "CHANGESET_GAPS", frozenset())  # absent in a build older than 2D
scheduler.CHANGESET_GAPS = frozenset()      # this check measures exactly what the pin hides


class Inline:
    """The in-process side: the same facade a Rig builds, with no pool."""

    def __init__(self):
        self.doc = FoamApp.newDocument("Gap_%s" % uuid4().hex[:6])
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        for family in state_mirror.families():
            family.register_all(self.facade)
        self.dropped = []      # BUG-2458 gate: "<op>: <object>.<property> (journal|filter)"

    def run(self, op, **params):
        with WriteWatch(self.doc) as watch:
            result = self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))
        self.dropped += ["%s: %s" % (op, d) for d in watch.dropped()]
        return result


class Routed:
    def __init__(self, rig):
        self.rig, self.doc, self.facade = rig, rig.doc, rig.facade
        self.routes = []

    def run(self, op, **params):
        command = self.rig.cmd(op, **params)
        self.routes.append((op, self.rig.sched.classify(command)))
        receipt = self.rig.sched.submit(command)
        self.rig.pump(lambda: receipt.done, 300)
        return receipt.result


def artifact(result, kind):
    return next((a.payload for a in (result.artifacts if result else ()) if a.kind == kind), None)


def body(doc, name):
    obj = doc.getObject(name) if name else None
    shape = getattr(obj, "Shape", None)
    return None if shape is None else (shape.Volume, len(shape.Faces), len(shape.Edges))


def region_faces(side, sem_id):
    if not sem_id:
        return None
    membership = side.facade._regions.memberships.get((SemanticId.parse(str(sem_id)), side.facade.head))
    # a ref names its document; the two sides run in documents of different names
    return sorted(str(ref).split("#", 1)[-1] for ref in membership.members) if membership else []


def continuity(side):
    a = Part.makeCylinder(10.0, 20.0).Faces[0]
    b = Part.makeCylinder(10.0, 20.0, V(0, 0, 20)).Faces[0]
    obj = side.doc.addObject("Part::Feature", "Pair")
    obj.Shape = Part.Compound([a, b])
    side.doc.recompute()
    undo = side.doc.UndoCount
    r = side.run("CAD.ANALYZE.CONTINUITY", target="Pair")
    return {"ok": bool(r and r.succeeded), "stored": len(qr.load_reports(side.doc)),
            "report": bool(artifact(r, "quality_continuity_report")), "undo": side.doc.UndoCount - undo}


def autoprep(side):
    dirty = fx.build(side.doc, "Dirty")
    passage = fx.passage_face_index(dirty.Shape)
    named = side.run("SEM.SURFACE.CREATE", name="Passage", role="wall", members=["Dirty.Face%d" % passage])
    before = {o.Name for o in side.doc.Objects}
    control = side.run("PREP.AUTO", target="Dirty", preset="external_aero")
    made = [o.Name for o in side.doc.Objects if o.Name not in before]
    before = {o.Name for o in side.doc.Objects}
    sem_id = (artifact(named, "semantic_region") or {}).get("sem_id")
    protected = side.run("PREP.AUTO", target="Dirty", preset="external_aero", protect_regions=[sem_id])
    kept = [o.Name for o in side.doc.Objects if o.Name not in before and getattr(o, "Shape", None)
            and o.Shape.Solids]
    return {"named": bool(named and named.succeeded), "control": bool(control and control.succeeded),
            "control_message": "" if control is None or control.succeeded else control.message,
            "control_bodies": [body(side.doc, n) for n in made if body(side.doc, n) and body(side.doc, n)[0]],
            "protected": bool(protected and protected.succeeded),
            "protected_message": "" if protected is None or protected.succeeded else protected.message,
            "protected_bodies": [body(side.doc, n) for n in kept]}


def periodic(side):
    def feature(name, shape):
        obj = side.doc.addObject("Part::Feature", name)
        obj.Shape = shape
    import math
    feature("Ring", Part.makeCylinder(50.0, 20.0).cut(Part.makeCylinder(10.0, 20.0)))
    posts = [Part.makeCylinder(3.0, 20.0, V(30 * math.cos(math.radians(120 * k)),
                                           30 * math.sin(math.radians(120 * k)), 0)) for k in range(3)]
    feature("Posts", Part.Compound(posts))
    side.doc.recompute()
    r = side.run("CFD.SUBTRACT_OBSTACLE", enclosure="Ring", obstacle="Posts", name="Fluid")
    fluid = side.doc.getObject("Fluid")
    outer = next(i for i, x in enumerate(fluid.Shape.Faces, 1)
                 if isinstance(x.Surface, Part.Cylinder) and abs(x.Surface.Radius - 50.0) < 1e-9)
    side.run("SEM.SURFACE.CREATE", name="Outer wall", role="wall", members=["Fluid.Face%d" % outer])
    r = side.run("CFD.PERIODIC_SECTOR", object="Fluid", axis=[0, 0, 1], angle=Quantity(120.0, "deg"),
                 start=Quantity(60.0, "deg"))
    p = artifact(r, "periodic_sector") or {}
    return {"ok": bool(r and r.succeeded), "message": "" if r is None or r.succeeded else r.message,
            "body": body(side.doc, p.get("result")),
            "side_a": region_faces(side, p.get("side_a")), "side_b": region_faces(side, p.get("side_b")),
            "interface": bool(p.get("interface")),
            "regions": sorted(r.display_name for r in side.facade._regions.regions.values()),
            "pairing": pairing(side.facade._regions, p),
            "pairing_after_reopen": pairing(reopened(side), p)}


def pairing(table, p):
    """BUG-2254: the pairing as the model records it (on the interface region), not the artifact's ids."""
    region = table.regions.get(SemanticId.parse(p["interface"])) if p.get("interface") else None
    pair = getattr(region, "pair", None)
    if pair is None:
        return None
    name = lambda sid: getattr(table.regions.get(sid), "display_name", None) if sid else None  # noqa: E731
    return {"kind": pair.kind, "sides_match_artifact": [str(pair.side_a), str(pair.side_b)] ==
            [p.get("side_a"), p.get("side_b")], "side_a": name(pair.side_a), "side_b": name(pair.side_b),
            "parent_a": name(pair.parent_a), "parent_b": name(pair.parent_b)}


def reopened(side):
    """The names a save and reopen of this document give back."""
    import os
    import tempfile
    from foamcad.revision.persistence import load_from_document, save_to_document
    path = os.path.join(tempfile.mkdtemp(prefix="gap_"), "periodic.FCStd")
    save_to_document(side.doc, side.facade._regions)
    side.doc.saveCopy(path)      # saveAs + openDocument would hand back this same open document
    again = FoamApp.openDocument(path)
    try:
        return load_from_document(again)
    finally:
        FoamApp.closeDocument(again.Name)


def flexible(side):
    """BUG-2458: AssemblyLink.Rigid through two presses, undo and save/reopen; INSERT rigid=False on a new link."""
    import os
    import tempfile
    side.run("CAD.PRIMITIVE.CREATE", kind="box", name="Inner", length=mm(3), width=mm(3), height=mm(3))
    asm = side.run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
    sub = side.run("CAD.ASSEMBLY.CREATE", name="Sub").created[0].identifier
    side.run("CAD.ASSEMBLY.INSERT", assembly=sub, source="Inner", name="L_Inner")
    link = side.run("CAD.ASSEMBLY.INSERT", assembly=asm, source=sub, name="L_Sub").created[0].identifier
    rigid = lambda: bool(side.doc.getObject(link).Rigid)  # noqa: E731
    group = lambda: len(getattr(side.doc.getObject(link), "Group", []) or [])  # noqa: E731
    out = {"inserted": rigid()}
    r = side.run("CAD.ASSEMBLY.FLEXIBLE", assembly=asm, targets=[link], flexible=True)
    out["first"], out["first_ok"], out["first_group"] = rigid(), bool(r and r.succeeded), group()
    r = side.run("CAD.ASSEMBLY.FLEXIBLE", assembly=asm, targets=[link], flexible=False)
    out["second"], out["second_ok"] = rigid(), bool(r and r.succeeded)
    side.doc.undo()
    out["undo"] = rigid()
    side.doc.redo()
    out["redo"] = rigid()
    side.run("CAD.ASSEMBLY.FLEXIBLE", assembly=asm, targets=[link], flexible=True)
    path = os.path.join(tempfile.mkdtemp(prefix="gap_"), "flexible.FCStd")
    side.doc.saveCopy(path)      # saveAs + openDocument would hand back this same open document
    again = FoamApp.openDocument(path)
    try:
        out["reopened"] = bool(again.getObject(link).Rigid)
    finally:
        FoamApp.closeDocument(again.Name)
    loose = side.run("CAD.ASSEMBLY.INSERT", assembly=asm, source=sub, name="L_Loose", rigid=False)
    out["insert_rigid_false"] = bool(side.doc.getObject(loose.created[0].identifier).Rigid) if loose else None
    return out


def suppressed(side):
    """F-12-27: the placement a suppressed PartDesign primitive keeps, over two presses, Undo and Redo."""
    made = side.doc.addObject("PartDesign::Body", "Body")
    box = made.newObject("PartDesign::AdditiveBox", "Box")
    box.Length, box.Width, box.Height = 20, 20, 10
    boss = made.newObject("PartDesign::AdditiveCylinder", "Boss")
    boss.Radius, boss.Height = 3, 8
    boss.Placement = FoamApp.Placement(V(10, 10, 10), FoamApp.Rotation(V(0, 0, 1), 30))
    side.doc.recompute()
    state = lambda: (round(made.Shape.Volume, 6), list(boss.Placement.Base), bool(boss.Suppressed))  # noqa: E731
    out = {"before": state()}
    out["ok"] = [side.run("CAD.FEATURE.SUPPRESS", object="Boss", suppressed=True).succeeded]
    out["off"] = state()
    out["ok"].append(side.run("CAD.FEATURE.SUPPRESS", object="Boss", suppressed=False).succeeded)
    out["on"] = state()
    side.doc.undo()
    out["undo"] = state()
    out["ok"].append(side.run("CAD.FEATURE.SUPPRESS", object="Boss", suppressed=False).succeeded)
    out["on again"] = state()
    return out


def drawing(side):
    """BUG-2458 gate coverage for TechDraw (DrawProjGroup/DrawView onChanged return early): sheet, views, dimension."""
    side.run("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(40), width=mm(20), height=mm(10))
    sheet = side.run("DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")
    base = side.run("DRAWING.VIEW.BASE", sheet="Sheet", source="Block", direction="front", name="Front")
    top = side.run("DRAWING.VIEW.PROJECTED", base="Front", direction="top", name="Top")
    edge = next(i for i, e in enumerate(side.doc.getObject("Block").Shape.Edges, 1)
                if abs(e.Length - 40.0) < 1e-9)
    dim = side.run("DRAWING.DIMENSION", view="Front", edge="Block.Edge%d" % edge, kind="auto", name="D1")
    refresh = side.run("DRAWING.REFRESH", sheet="Sheet")
    views = sorted((o.Name, o.TypeId, round(float(getattr(o, "Scale", 0) or 0), 9))
                   for o in side.doc.Objects if o.TypeId.startswith("TechDraw::"))
    return {"ok": [bool(r and r.succeeded) for r in (sheet, base, top, dim, refresh)], "views": views}


# Properties the persistence filter (Transient / NoPersist, the rule Save uses) leaves out on purpose, with where the
# receiver gets them from. A filtered property not listed here fails the sweep below (journal_audit, 2D/bug2458).
FILTERED_BY_DESIGN = {
    "_GroupTouched": "runtime flag of GroupExtension",
    "_LinkTouched": "runtime flag of LinkBaseExtension",
    "_ChildCache": "runtime cache of LinkBaseExtension",
    "_Body": "PartDesign weak link, set from the Body's Group on the receiver",
    "PreviewShape": "PartDesign task-panel preview, made by recomputePreview() in the GUI process only",
    "Group": "App::Origin / LocalCoordinateSystem mirror of OriginFeatures",
    "Shape": "Part::Compound2 and Draft link arrays: rebuilt by onDocumentRestored(), run after every apply",
    "Urls": "App::VRMLObject: rebuilt from Resources on restore",
    "TypeTransient": "App::FeatureTest, a test type",
}


def property_sweep():
    """BUG-2458 class gate: write every property of one object of every creatable type back with its own value; each
    write must reach the change set unless the persistence filter drops it by design (FILTERED_BY_DESIGN)."""
    for m in ("Draft", "Surface", "Import", "TechDraw", "Spreadsheet", "Assembly", "PartDesign", "Sketcher"):
        try:
            __import__(m)
        except Exception:
            pass
    doc = FoamApp.newDocument("Sweep_%s" % uuid4().hex[:6])
    made = 0
    for t in doc.supportedTypes():
        try:
            doc.addObject(t, "N%03d" % made)
            made += 1
        except Exception:
            pass
    doc.recompute()
    journal, filtered = set(), set()
    for obj in list(doc.Objects):
        for prop in list(obj.PropertiesList):
            if prop in ("Label", "Label2", "ExpressionEngine", "Proxy"):
                continue
            try:
                value = getattr(obj, prop)
            except Exception:
                continue
            with WriteWatch(doc) as watch:
                try:
                    setattr(obj, prop, value)
                except Exception:
                    continue
            for item in watch.dropped():
                name_prop, kind = item.rsplit(" (", 1)
                o = doc.getObject(name_prop.split(".", 1)[0])
                key = "%s.%s" % (o.TypeId if o else "?", name_prop.split(".", 1)[1])
                if kind.startswith("journal"):
                    journal.add(key)
                elif name_prop.split(".", 1)[1] not in FILTERED_BY_DESIGN:
                    filtered.add(key)
    FoamApp.closeDocument(doc.Name)
    check(made >= 200 and not journal, "every property of %d object types reaches the change journal when written%s"
          % (made, "" if not journal else " (%d missed: %s)" % (len(journal), ", ".join(sorted(journal)[:10]))))
    check(not filtered, "every property the persistence filter drops is listed with its reason%s"
          % ("" if not filtered else " (unlisted: %s)" % ", ".join(sorted(filtered)[:10])))


def same(a, b):
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) <= 1e-9 * max(1.0, abs(a))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return a == b


try:
    for name, case in (("CAD.ANALYZE.CONTINUITY", continuity), ("PREP.AUTO", autoprep),
                       ("CFD.PERIODIC_SECTOR", periodic), ("CAD.ASSEMBLY.FLEXIBLE", flexible),
                       ("CAD.FEATURE.SUPPRESS", suppressed), ("DRAWING.VIEW.BASE", drawing)):
        inline_side = Inline()
        inline = case(inline_side)
        # W7-X22: closed before the routed run. Left open it held the same names, so a plain source name (the
        # Flexible case's INSERT source="Inner") was in two open documents and is refused as ambiguous (BUG-3458)
        FoamApp.closeDocument(inline_side.doc.Name)
        rig = Rig(workers=1)       # a fresh document and pool per case
        try:
            routed_side = Routed(rig)
            routed = case(routed_side)
        finally:
            rig.close()
        print("  [info] %s routes %s" % (name, routed_side.routes), flush=True)
        print("  [info] %s in process %s" % (name, inline), flush=True)
        print("  [info] %s on a worker %s" % (name, routed), flush=True)
        check(any(op == name and kind == "routed" for op, kind in routed_side.routes), "%s was routed" % name)
        check(same(inline, routed), "%s: a worker run gives the in-process model" % name)
        check(not inline_side.dropped, "%s case: every property its facade ops write is in the change set%s"
              % (name, "" if not inline_side.dropped else " (dropped: %s)" % ", ".join(inline_side.dropped[:8])))
        if name == "CAD.ASSEMBLY.FLEXIBLE":
            for side, r in (("in process", inline), ("on a worker", routed)):
                check(r["inserted"] is True and r["first"] is False and r["second"] is True and r["undo"] is False
                      and r["redo"] is True and r["reopened"] is False,
                      "BUG-2458 Rigid %s: inserted True, press False, press True, undo False, redo True, reopened "
                      "False (got %s)" % (side, {k: r[k] for k in ("inserted", "first", "second", "undo", "redo",
                                                                  "reopened")}))
                check(r["insert_rigid_false"] is False, "INSERT rigid=False gives a flexible link %s" % side)
        if name == "CAD.FEATURE.SUPPRESS":
            for side, r in (("in process", inline), ("on a worker", routed)):
                check(r["on"] == r["before"] == r["on again"], "F-12-27 the boss comes back at its place %s (got %s)" % (side, r))
        if name == "CFD.PERIODIC_SECTOR":
            for side, result in (("in process", inline), ("on a worker", routed)):
                check(bool(result["pairing"]) and result["pairing"]["kind"] == "cyclic"  # FoamMesh F3: the sector pair is a cyclic
                      and result["pairing"]["sides_match_artifact"], "periodic pair recorded %s" % side)
                check(bool(result["pairing"]) and result["pairing_after_reopen"] == result["pairing"],
                      "periodic pair survives save and reopen %s" % side)
    property_sweep()
finally:
    scheduler.CHANGESET_GAPS = GAPS
finish("changeset_gaps_check")
