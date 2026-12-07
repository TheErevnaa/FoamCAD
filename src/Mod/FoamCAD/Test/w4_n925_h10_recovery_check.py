# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 round 2, H-10: CFD recovery done fully (BUG-1864 / 1863 / 1865 residuals).

Route for every step: "headless facade" (FoamCADCmd).  Oracle: Plan/artifacts/plan015-W4-20261024/H-10/ORACLE.md,
declared before the first run.  Fixture B of N9-25 (block 120^3 minus a sphere and four ports).

  R. re-running CFD.EXTRACT_INTERNAL on edited walls replaces the stale fluid in ONE undoable step, keeping region
     names and roles where the faces are still recognised, and lists what could not be carried.
  P. explicit `port_roles` on the op sets the opening roles in the same call (no name inference).
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

import _volume_fixtures as vf  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, LifecycleState, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]
HALF = 60.0


def check(ok, label, detail=""):
    detail = str(detail)
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + detail[:300]) if detail else ""), flush=True)
    if not ok:
        _failures.append(label)
    return bool(ok)


def note(text):
    print("     -> %s" % text, flush=True)


def rel(a, b):
    return abs(a - b) / max(abs(b), 1e-12)


def art(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def landed(result):
    return result.status in (LifecycleState.COMMITTED, LifecycleState.REQUIRES_REVIEW)


def plenum(radius):
    block = Part.makeBox(2 * HALF, 2 * HALF, 2 * HALF, V(-HALF, -HALF, -HALF))

    def cyl(r, length, d):
        return Part.makeCylinder(r, length, V(0, 0, 0), V(*d))
    return block.cut([Part.makeSphere(radius), cyl(4, 70, (1, 0, 0)), cyl(4, 70, (-1, 0, 0)), cyl(4, 70, (0, 1, 0)),
                      cyl(4, 40, (0, 0, 1))])


class Session:
    def __init__(self, tag):
        self.doc = FoamApp.newDocument("w4h10_%s" % tag)
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        for register in (register_cad, register_prep, register_cfd, register_naming, register_publish):
            register(self.facade)

    def run(self, command_id, **params):
        _n[0] += 1
        return self.facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.API,
                                           expected_revision=self.graph.head, mode=ExecutionMode.EXECUTE,
                                           idempotency_key="w4h10-%d" % _n[0], params=params))

    def add(self, name, shape):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        self.doc.recompute()
        return obj

    def by_name(self, display):
        return next((r for r in self.regions.regions.values() if r.display_name == display), None)

    def members(self, region):
        m = self.regions.memberships.get((region.sem_id, self.graph.head.rev_id if hasattr(self.graph.head, "rev_id")
                                          else self.graph.head))
        return list(m.members) if m else []

    def fluids(self):
        return [o.Name for o in self.doc.Objects if "FoamCADExtraction" in getattr(o, "PropertiesList", ())]

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def openings(s, wall):
    r = s.run("CFD.DETECT_OPENINGS", walls=[wall])
    props = (art(r, "opening_proposals") or {}).get("proposals", [])
    return {tuple(round(c) for c in p["centre"]): p["id"] for p in props}


def journey_replace():
    print("\nR. re-extract replaces the stale fluid (BUG-1864)")
    s = Session("replace")
    try:
        wall = s.add("Wall", plenum(15.0)).Name
        pid = openings(s, wall)
        check(len(pid) == 3, "setup: 3 openings detected", sorted(pid))
        names = {pid[(60, 0, 0)]: "Inlet", pid[(0, 60, 0)]: "Outlet", pid[(-60, 0, 0)]: "Heater cap"}
        kw = dict(walls=[wall], caps_accepted=list(pid.values()), port_names=names)
        r = s.run("CFD.EXTRACT_INTERNAL", name="Fluid", **kw)
        if not check(landed(r), "setup: fluid extracted with port names", r.message):
            return
        old = r.created[0].identifier
        regs = {a.payload["display_name"]: a.payload for a in r.artifacts if a.kind == "semantic_region"}
        cav = ((art(r, "extracted_cavities") or {}).get("cavities") or [{}])[0].get("region")
        check(s.doc.getObject(old).Shape.Volume > 0 and len(s.doc.getObject(old).Shape.Faces) == 9,
              "setup: 9-face fluid", len(s.doc.getObject(old).Shape.Faces))
        for display, role in (("Inlet", "inlet"), ("Outlet", "outlet")):
            rr = s.run("SEM.SURFACE.CLASSIFY", region=regs[display]["sem_id"], role=role)
            check(landed(rr), "setup: %s classified %s" % (display, role), rr.message)
        caps = {int(f.replace("Face", "")) for f in
                [p["fluid_face"] for p in (art(r, "internal_extraction") or {}).get("ports", [])]}
        wall_faces = [i for i in range(1, 10) if i not in caps]
        rr = s.run("SEM.SURFACE.CREATE", name="Manifold wall", role="wall",
                   members=["%s.Face%d" % (old, i) for i in wall_faces])
        check(landed(rr) and len(wall_faces) == 6, "setup: Manifold wall over 6 faces", rr.message)
        rr = s.run("SEM.RENAME.DISPLAY", region=cav, name="Air")
        check(landed(rr), "setup: volume region renamed Air", rr.message)
        air_id = str(s.by_name("Air").sem_id) if s.by_name("Air") else None
        before = {n: s.by_name(n).role.value for n in ("Inlet", "Outlet", "Heater cap", "Manifold wall", "Air")
                  if s.by_name(n)}
        note("regions before: %s" % before)

        # the walls change outside the facade (R 15 -> 18)
        s.doc.getObject(wall).Shape = plenum(18.0)
        s.doc.recompute()
        rr = s.run("PUB.VALIDATE_PACKAGE", require_fluid_volume=True)
        payload = art(rr, "package_validation") or {}
        advice = " ".join(b.get("why", "") for b in payload.get("blocking", []) if "STALE" in b["id"])
        low = advice.lower()
        check("CFD.EXTRACT_INTERNAL" in advice and "replaces" in low and "undo" in low and "delete" not in low,
              "finding: the advice is 'run CFD.EXTRACT_INTERNAL again', says it replaces the fluid in one undo step, "
              "and does not ask for a delete", advice[:400])

        # a dependant of the stale fluid: refused, names it, nothing changes
        box = s.add("Probe", Part.makeBox(5, 5, 5, V(1, 1, 1)))
        dep = s.doc.addObject("Part::Cut", "Dependant")
        dep.Base, dep.Tool = s.doc.getObject(old), box
        s.doc.recompute()
        n_obj = len(s.doc.Objects)
        rr = s.run("CFD.EXTRACT_INTERNAL", name="FluidR18", **kw)
        check(not rr.succeeded and "Dependant" in str(rr.message) and len(s.doc.Objects) == n_obj
              and s.doc.getObject(old) is not None,
              "dependant: replacement refused naming Dependant, document unchanged", rr.message)
        s.doc.removeObject("Dependant")
        s.doc.removeObject("Probe")
        s.doc.recompute()

        # a locked region on the stale fluid: refused, names it, nothing changes
        inlet = s.by_name("Inlet")
        inlet.lock("test")
        rr = s.run("CFD.EXTRACT_INTERNAL", name="FluidR18", **kw)
        check(not rr.succeeded and "Inlet" in str(rr.message) and "locked" in str(rr.message)
              and s.doc.getObject(old) is not None,
              "locked: replacement refused naming the locked region Inlet", rr.message)
        s.by_name("Inlet").unlock()  # a refused command restores the table: look the region up again

        # the replacement: one call, no delete
        undo_before = s.doc.UndoCount
        rr = s.run("CFD.EXTRACT_INTERNAL", name="FluidR18", **kw)
        if not check(landed(rr), "replace: ONE CFD.EXTRACT_INTERNAL call (no delete) lands", rr.message):
            return
        new = rr.created[0].identifier if rr.created else None
        v18 = vf.plenum_volume(18.0, 4.0, [60.0, 60.0, 60.0, 40.0])
        fl = s.fluids()
        check(s.doc.getObject(old) is None and fl == [new],
              "replace: the stale fluid %s is gone, exactly one fluid object remains (%s)" % (old, fl), fl)
        shape = s.doc.getObject(new).Shape if new else None
        check(shape is not None and rel(shape.Volume, v18) < 1e-6 and len(shape.Faces) == 9,
              "replace: new fluid matches the R=18 closed form %.6f, 9 faces" % v18, shape and shape.Volume)
        check(s.doc.UndoCount - undo_before == 1, "replace: ONE undo step (%d -> %d)" % (undo_before, s.doc.UndoCount))
        after = {n: s.by_name(n).role.value for n in ("Inlet", "Outlet", "Heater cap", "Manifold wall", "Air")
                 if s.by_name(n)}
        check(after == before, "regions: names and roles kept (%s)" % after, (before, after))
        check(s.by_name("Air") is not None and str(s.by_name("Air").sem_id) == air_id,
              "regions: the volume region keeps its sem_id and name 'Air'", s.by_name("Air") and s.by_name("Air").sem_id)
        for n in ("Inlet", "Outlet", "Heater cap"):
            reg = s.by_name(n)
            mem = s.members(reg) if reg else []
            ok = len(mem) == 1 and mem[0].object_name == new and \
                abs(shape.getElement(mem[0].subelement).Area - math.pi * 16) < 1e-6
            check(ok, "regions: %s is on the NEW fluid's cap face (area pi*16)" % n, [str(m) for m in mem])
        wall_reg = s.by_name("Manifold wall")
        wmem = s.members(wall_reg) if wall_reg else []
        check(len(wmem) == 1 and wmem[0].object_name == new
              and abs(shape.getElement(wmem[0].subelement).Area - math.pi * 16) < 1e-6,
              "regions: Manifold wall keeps only the unchanged end disc (z=40, area pi*16): 1 of 6", [str(m) for m in wmem])
        rep = art(rr, "stale_replacement") or {}
        lost = rep.get("members_not_carried") or []
        check(rep.get("replaced") == [old] and len(lost) == 5 and len(wmem) + len(lost) == 6,
              "artifact: stale_replacement lists the replaced object and the 5 members not carried (1+5=6)",
              {k: (v if k != "regions" else "...") for k, v in rep.items()})
        kept = {x.get("display_name"): x.get("role") for x in rep.get("regions_kept", [])}
        check(kept.get("Inlet") == "inlet" and kept.get("Outlet") == "outlet",
              "artifact: regions_kept names the regions and the roles they kept", kept)
        check(any("replaced" in w.lower() and old in w for w in rr.warnings),
              "warning: the call says it replaced the stale fluid", rr.warnings)

        # undo / redo are one step each
        u = s.run("DOC.HISTORY.UNDO")
        check(landed(u) and s.doc.getObject(old) is not None and s.doc.getObject(new) is None
              and s.by_name("Inlet") is not None and s.by_name("Inlet").role.value == "inlet"
              and s.members(s.by_name("Inlet"))[0].object_name == old,
              "undo: ONE undo restores the stale fluid and its regions, removes the replacement", u.message)
        u = s.run("DOC.HISTORY.REDO")
        check(landed(u) and s.doc.getObject(old) is None and s.doc.getObject(new) is not None,
              "redo: brings the replacement back", u.message)

        # a CURRENT fluid is not replaced: the same call adds a second one (unchanged behaviour)
        before_objs = set(s.fluids())
        rr = s.run("CFD.EXTRACT_INTERNAL", name="Second", **{**kw, "port_names": {k: v + " B" for k, v in names.items()}})
        check(landed(rr) and len(s.fluids()) == len(before_objs) + 1 and new in s.fluids(),
              "current: a fluid that is not stale is left alone", s.fluids())
    finally:
        s.close()


def journey_roles():
    print("\nP. explicit port_roles on the op (BUG-1863 residual)")
    s = Session("roles")
    try:
        wall = s.add("Wall", plenum(15.0)).Name
        pid = openings(s, wall)
        a, b, c = pid[(60, 0, 0)], pid[(0, 60, 0)], pid[(-60, 0, 0)]
        names = {a: "Inlet", b: "Outlet", c: "Heater cap"}
        base = dict(walls=[wall], caps_accepted=[a, b, c], port_names=names)
        n_obj = len(s.doc.Objects)
        for label, roles, word in (("unknown role", {a: "inlt"}, "inlet"),
                                   ("volume role", {a: "fluid_volume"}, "inlet"),
                                   ("id without a name", {"Wall:O9": "inlet"}, "port_names")):
            r = s.run("CFD.EXTRACT_INTERNAL", name="Fluid", port_roles=roles, **base)
            check(not r.succeeded and word in str(r.message) and len(s.doc.Objects) == n_obj and not s.fluids(),
                  "refused before any change: %s, names '%s'" % (label, word), r.message)
        r = s.run("CFD.EXTRACT_INTERNAL", name="Fluid", **base)
        check(landed(r), "no port_roles: extraction lands", r.message)
        roles0 = {n: s.by_name(n).role.value for n in names.values()}
        check(set(roles0.values()) == {"unclassified"},
              "no inference: a port NAMED Inlet/Outlet stays unclassified without port_roles", roles0)
        s.run("DOC.HISTORY.UNDO")
        r = s.run("CFD.EXTRACT_INTERNAL", name="Fluid", port_roles={a: "inlet", b: "outlet"}, **base)
        if not check(landed(r), "port_roles={inlet,outlet}: extraction lands", r.message):
            return
        got = {n: s.by_name(n).role.value if s.by_name(n) else None for n in names.values()}
        check(got == {"Inlet": "inlet", "Outlet": "outlet", "Heater cap": "unclassified"},
              "port_roles: Inlet/Outlet carry inlet/outlet straight from the call, Heater cap unclassified", got)
        # EXTRACT_PREPARED forwards the key
        from foamcad.cfd import extraction_workflow as ew  # noqa: PLC0415
        import inspect  # noqa: PLC0415
        check("port_roles" in inspect.getsource(ew), "CFD.EXTRACT_PREPARED forwards port_roles to the extraction")
    finally:
        s.close()


def main():
    for journey in (journey_replace, journey_roles):
        try:
            journey()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(False, "%s completed without exception" % journey.__name__, "%s: %s" % (type(exc).__name__, exc))
    print("\nH-10 CFD RECOVERY: %d failed" % len(_failures))
    for f in _failures:
        print("  FAILED: %s" % f)
    if _failures:
        raise SystemExit(1)
    print("ALL PASS")


main()
