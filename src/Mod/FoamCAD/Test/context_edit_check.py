# SPDX-License-Identifier: LGPL-2.1-or-later
"""B8 / AS-10: in-context (top-down) editing of a part inside its assembly (native FoamCADCmd).

Fixture: an assembly with three occurrences (links) of three parts: PartA (the host that is edited in
place), PartB (a sibling whose top face is referenced) and PartC. Everything goes through the facade
(CAD.CONTEXT.*) and the result is measured against geometry read straight from the kernel
(`Part.getShape`), not from the handler's own record. Covers Q06's variants for in-context references:
controlled updates (automatic / manual / frozen), a missing sibling, a changed face, a cycle (refused
before anything is made), where-used, repair/break, one undo per operation, save + reopen, and the
sketch-on-sibling-face contract (CAD.SKETCH.CREATE refuses a sibling face when told its host).

    python Distribution/run_checks.py --filter context_edit_check --no-units --no-native
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from uuid import uuid4

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PASS, FAIL = "  [PASS]", "  [FAIL]"
_failures: list[str] = []
mm = lambda v: Quantity(float(v), "mm")  # noqa: E731


def check(condition, description):
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def make_facade(doc):
    facade = Facade(document=doc, graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
    register_all(facade)
    return facade


def run(facade, op, **params):
    return facade.execute(Command(op, Actor.USER, Source.GUI, facade.head, uuid4().hex, params))


def payload(result, kind):
    for artifact in result.artifacts:
        if artifact.kind == kind:
            return artifact.payload
    return None


def refused(result, *needles):
    text = " ".join([str(getattr(result, "message", "")), " ".join(str(w) for w in result.warnings or ())])
    return (not result.succeeded) and all(n.lower() in text.lower() for n in needles), text


def box_part(doc, name, size, position=(0, 0, 0)):
    part = doc.addObject("App::Part", name)
    box = doc.addObject("Part::Feature", "Shape" + name)
    shape = Part.makeBox(*size)
    shape.translate(FoamApp.Vector(*position))
    box.Shape = shape
    part.addObject(box)
    return part, box


def world_plane(link, obj, sub):
    face = Part.getShape(link, f"{obj.Name}.{sub}", needSubElement=True)
    return face.CenterOfMass, face.normalAt(0, 0)


def datum_world(host_link, datum):
    return (host_link.Placement * datum.Placement).Base


def build():
    doc = FoamApp.newDocument("Ctx")
    doc.UndoMode = 1
    facade = make_facade(doc)
    pa, box_a = box_part(doc, "PartA", (10, 10, 10))
    pb, box_b = box_part(doc, "PartB", (20, 20, 10))
    pc, box_c = box_part(doc, "PartC", (5, 5, 5))
    asm = doc.getObject(run(facade, "CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier)
    links = {}
    for key, part, at in (("LA", pa, (0, 0, 0)), ("LB", pb, (50, 0, 0)), ("LC", pc, (0, 50, 0))):
        made = run(facade, "CAD.ASSEMBLY.INSERT", assembly=asm.Name, source=part.Name, name=key)
        link = doc.getObject(made.created[0].identifier)
        link.Placement = FoamApp.Placement(FoamApp.Vector(*at), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 30))
        links[key] = link
    doc.recompute()
    return doc, facade, asm, pa, pb, pc, box_b, links


def main() -> int:
    print("=" * 72)
    print("FoamCAD B8 in-context editing (AS-10)")
    print("=" * 72)
    doc, facade, asm, pa, pb, pc, box_b, links = build()
    common = dict(assembly=asm.Name, host="LA", sibling="LB", object=box_b.Name)

    print("\n[1] Refusals leave the model untouched")
    before = len(doc.Objects)
    for label, params, needles in (
        ("unknown sibling", dict(common, sibling="Nope", kind="face_plane", subelement="Face6"), ("Nope", "assembly")),
        ("face that does not exist", dict(common, kind="face_plane", subelement="Face99"), ("Face99",)),
        ("host is its own sibling", dict(common, sibling="LA", object="ShapePartA", kind="face_plane",
                                         subelement="Face6"), ("itself",)),
        ("unknown kind", dict(common, kind="solid", subelement="Face6"), ("face_plane",)),
        ("edge subelement for a face", dict(common, kind="face_plane", subelement="Edge1"), ("face",)),
    ):
        r = run(facade, "CAD.CONTEXT.REFERENCE", **params)
        ok, text = refused(r, *needles)
        check(ok, f"{label} refused ({text[:90]})")
    check(len(doc.Objects) == before, f"no object created by refused calls ({len(doc.Objects)} == {before})")

    print("\n[2] A sibling face becomes a controlled datum in the host")
    r = run(facade, "CAD.CONTEXT.REFERENCE", **common, kind="face_plane", subelement="Face6", name="TopB")
    check(r.succeeded, f"reference created ({r.status.value}: {r.message})")
    info = payload(r, "context_reference") or {}
    datum = doc.getObject(info.get("object", "TopB"))
    check(datum is not None and datum in pa.Group, "datum lives inside the host part (PartA)")
    centre, normal = world_plane(links["LB"], box_b, "Face6")
    got = datum_world(links["LA"], datum)
    check(abs(got.z - centre.z) < 1e-6, f"datum height equals the sibling face height: {got.z:.6f} vs {centre.z:.6f}")
    check(abs(got.x - centre.x) < 1e-6 and abs(got.y - centre.y) < 1e-6,
          f"datum sits on the face centre in the assembly frame ({got.x:.4f}, {got.y:.4f})")
    axis = (links["LA"].Placement.Rotation * datum.Placement.Rotation).multVec(FoamApp.Vector(0, 0, 1))
    check(axis.getAngle(normal) < 1e-6, f"datum normal equals the face normal (angle {axis.getAngle(normal):.2e} rad)")
    check(info.get("state") == "current" and info.get("mode") == "automatic", "state current, mode automatic by default")
    doc.recompute()
    vol = Part.getShape(pa).Volume, Part.getShape(asm).Volume
    # PLAN-024 BUG-2983: a shown datum plane is unbounded and put an infinite face into both shapes (9.6e152)
    check(abs(vol[0] - 1000.0) < 1e-6 and abs(vol[1] - 5125.0) < 1e-3,
          f"host part and assembly keep their solid volume with the datum in them ({vol[0]:.6g}, {vol[1]:.6g})")

    print("\n[3] Sketch on the sibling face goes through the same reference")
    n = len(doc.Objects)
    r = run(facade, "CAD.CONTEXT.SKETCH", **common, subelement="Face6", name="TopB2", sketch_name="OnB")
    check(r.succeeded, f"CAD.CONTEXT.SKETCH ({r.status.value}: {r.message})")
    sk = doc.getObject("OnB")
    check(sk is not None and sk in pa.Group, "sketch lives inside the host part")
    sk_world = (links["LA"].Placement * sk.Placement).Base
    check(abs(sk_world.z - centre.z) < 1e-6, f"sketch plane height matches the sibling face ({sk_world.z:.6f})")
    d2 = doc.getObject((payload(r, "context_reference") or {}).get("object", "TopB2"))
    check(d2 is not None and d2.TypeId in ("Part::DatumPlane",) and
          any(o is d2 for o in (sk.AttachmentSupport[0][0],)), "sketch is attached to the controlled datum, not to the sibling")
    r = run(facade, "CAD.SKETCH.CREATE", support=box_b.Name, support_face=6, context_host="LA", assembly=asm.Name,
            name="Direct")
    ok, text = refused(r, "CAD.CONTEXT.SKETCH")
    check(ok, f"CAD.SKETCH.CREATE on a sibling face refused when it knows its host ({text[:80]})")
    r = run(facade, "CAD.SKETCH.CREATE", support=doc.getObject("ShapePartA").Name, support_face=6,
            context_host="LA", assembly=asm.Name, name="OwnFace")
    check(r.succeeded, f"sketch on the host's own face still works ({r.status.value})")

    print("\n[4] Automatic reference follows the sibling")
    v0 = (payload(r_ := run(facade, "CAD.CONTEXT.WHERE_USED", assembly=asm.Name), "context_where_used") or {})
    row0 = next(x for x in v0["references"] if x["link"] == "TopB")
    links["LB"].Placement = FoamApp.Placement(links["LB"].Placement.Base + FoamApp.Vector(0, 0, 5),
                                              links["LB"].Placement.Rotation)
    doc.recompute()
    v1 = payload(run(facade, "CAD.CONTEXT.WHERE_USED", assembly=asm.Name), "context_where_used")
    row1 = next(x for x in v1["references"] if x["link"] == "TopB")
    check(row1["state"] == "stale", f"sibling moved: link reads stale before update ({row1['state']})")
    r = run(facade, "CAD.CONTEXT.UPDATE", assembly=asm.Name, host="LA")
    check(r.succeeded, f"update ({r.status.value})")
    centre2, _n = world_plane(links["LB"], box_b, "Face6")
    got = datum_world(links["LA"], datum)
    check(abs(centre2.z - centre.z - 5) < 1e-9 and abs(got.z - centre2.z) < 1e-6,
          f"datum followed the sibling up 5 mm (z {got.z:.6f}, face {centre2.z:.6f})")
    v2 = payload(run(facade, "CAD.CONTEXT.WHERE_USED", assembly=asm.Name), "context_where_used")
    row2 = next(x for x in v2["references"] if x["link"] == "TopB")
    check(row2["state"] == "current" and row2["held_version"] != row0["held_version"], "state current, version advanced")

    print("\n[5] Manual and frozen modes")
    run(facade, "CAD.CONTEXT.UPDATE_MODE", assembly=asm.Name, host="LA", names=["TopB"], mode="manual")
    links["LB"].Placement = FoamApp.Placement(links["LB"].Placement.Base + FoamApp.Vector(0, 0, 3),
                                              links["LB"].Placement.Rotation)
    doc.recompute()
    run(facade, "CAD.CONTEXT.UPDATE", assembly=asm.Name, host="LA")
    z_manual = datum_world(links["LA"], datum).z
    check(abs(z_manual - centre2.z) < 1e-6, f"manual link ignored a plain update (z {z_manual:.4f})")
    run(facade, "CAD.CONTEXT.UPDATE", assembly=asm.Name, host="LA", names=["TopB"])
    z_named = datum_world(links["LA"], datum).z
    check(abs(z_named - (centre2.z + 3)) < 1e-6, f"naming the manual link applies it (z {z_named:.4f})")
    run(facade, "CAD.CONTEXT.UPDATE_MODE", assembly=asm.Name, host="LA", names=["TopB"], mode="frozen")
    links["LB"].Placement = FoamApp.Placement(links["LB"].Placement.Base + FoamApp.Vector(0, 0, 2),
                                              links["LB"].Placement.Rotation)
    doc.recompute()
    run(facade, "CAD.CONTEXT.UPDATE", assembly=asm.Name, host="LA", names=["TopB"])
    z_frozen = datum_world(links["LA"], datum).z
    check(abs(z_frozen - z_named) < 1e-6, "frozen link ignores even a named update")
    run(facade, "CAD.CONTEXT.UPDATE", assembly=asm.Name, host="LA", names=["TopB"], force=True)
    z_forced = datum_world(links["LA"], datum).z
    check(abs(z_forced - (z_named + 2)) < 1e-6, f"force=true applies a frozen link (z {z_forced:.4f})")
    run(facade, "CAD.CONTEXT.UPDATE_MODE", assembly=asm.Name, host="LA", names=["TopB"], mode="automatic")

    print("\n[6] The face disappears: flagged missing, last geometry kept, nothing moved silently")
    box_b.Shape = Part.makeCylinder(5, 10)   # three faces: Face6 is gone
    doc.recompute()
    keep = datum_world(links["LA"], datum)
    r = run(facade, "CAD.CONTEXT.UPDATE", assembly=asm.Name, host="LA")
    rep = payload(r, "context_update") or {}
    state = {x["link"]: x for x in rep.get("report", [])}.get("TopB", {})
    check(state.get("state") == "missing" and "Face6" in state.get("note", ""),
          f"state missing, note names the face ({state.get('note', '')[:80]})")
    check((datum_world(links["LA"], datum) - keep).Length < 1e-9, "datum kept its last geometry")
    check(any("TopB" in str(w) for w in r.warnings or ()), "update warns about the missing source")
    box_b.Shape = Part.makeBox(20, 20, 10)
    doc.recompute()
    r = run(facade, "CAD.CONTEXT.UPDATE", assembly=asm.Name, host="LA")
    st = {x["link"]: x for x in (payload(r, "context_update") or {}).get("report", [])}.get("TopB", {})
    check(st.get("state") == "current", f"source restored: back to current ({st.get('state')})")

    print("\n[7] The sibling occurrence is deleted")
    run(facade, "CAD.CONTEXT.REFERENCE", assembly=asm.Name, host="LA", sibling="LC", object="ShapePartC",
        kind="face_plane", subelement="Face6", name="TopC")
    asm.removeObject(links["LC"])
    doc.removeObject(links["LC"].Name)
    doc.recompute()
    wu = payload(run(facade, "CAD.CONTEXT.WHERE_USED", assembly=asm.Name), "context_where_used")
    rowc = next(x for x in wu["references"] if x["link"] == "TopC")
    check(rowc["state"] == "missing" and "LC" in rowc["note"], f"deleted sibling reads missing ({rowc['note'][:70]})")
    check(doc.getObject("TopC") is not None, "its datum survives with the last geometry")
    r = run(facade, "CAD.CONTEXT.REPAIR", assembly=asm.Name, host="LA", name="TopC", action="break")
    check(r.succeeded and doc.getObject("TopC") is not None, "break keeps the datum as independent geometry")
    after = payload(run(facade, "CAD.CONTEXT.WHERE_USED", assembly=asm.Name), "context_where_used")
    check(all(x["link"] != "TopC" for x in after["references"]), "the broken link is gone from where-used")

    print("\n[8] Cycles are refused before anything is made")
    pc2, box_c2 = box_part(doc, "PartD", (5, 5, 5))
    made = run(facade, "CAD.ASSEMBLY.INSERT", assembly=asm.Name, source=pc2.Name, name="LD")
    doc.recompute()
    n = len(doc.Objects)
    r = run(facade, "CAD.CONTEXT.REFERENCE", assembly=asm.Name, host="LB", sibling="LA", object="ShapePartA",
            kind="face_plane", subelement="Face6", name="Back")
    ok, text = refused(r, "cycle", "PartB", "PartA")
    check(ok, f"B referencing A (A already references B) refused, chain named ({text[:110]})")
    check(len(doc.Objects) == n, "model unchanged by the refused cycle")
    run(facade, "CAD.CONTEXT.REFERENCE", assembly=asm.Name, host="LD", sibling="LA", object="ShapePartA",
        kind="face_plane", subelement="Face6", name="DfromA")
    r = run(facade, "CAD.CONTEXT.REFERENCE", assembly=asm.Name, host="LB", sibling="LD", object="ShapePartD",
            kind="face_plane", subelement="Face6", name="BfromD")
    ok, text = refused(r, "cycle")
    check(ok, f"two-step cycle B -> D -> A -> B refused ({text[:110]})")

    print("\n[9] Where-used answers in both directions")
    wu = payload(run(facade, "CAD.CONTEXT.WHERE_USED", assembly=asm.Name), "context_where_used")
    used = wu["used_by"].get("LB", [])
    check(used and {u["host_definition"] for u in used} == {pa.Name}, f"LB is used by PartA only ({used})")
    check({u["host_definition"] for u in wu["used_by"].get("LA", [])} == {"PartD"}, "LA is used by PartD only")
    mine = [x["link"] for x in wu["references"] if x["host_definition"] == pa.Name]
    check({"TopB", "TopB2"} <= set(mine), f"PartA holds {sorted(mine)}")

    print("\n[10] Repoint, and one undo per operation")
    run(facade, "CAD.ASSEMBLY.INSERT", assembly=asm.Name, source=pc.Name, name="LE")
    doc.recompute()
    made = run(facade, "CAD.CONTEXT.REFERENCE", assembly=asm.Name, host="LA", sibling="LE", object="ShapePartC",
               kind="face_plane", subelement="Face6", name="FromD")
    check(made.succeeded, f"reference from a fresh sibling LE ({made.message})")
    r = run(facade, "CAD.CONTEXT.REPAIR", assembly=asm.Name, host="LA", name="FromD", action="repoint",
            sibling="LB", object=box_b.Name, subelement="Face6")
    check(r.succeeded, f"repoint to another sibling ({r.status.value}: {r.message})")
    d_from = doc.getObject("FromD")
    check(abs(datum_world(links["LA"], d_from).z - world_plane(links["LB"], box_b, "Face6")[0].z) < 1e-6,
          "repointed datum now sits on LB's face")
    n = len(doc.Objects)
    r = run(facade, "CAD.CONTEXT.REFERENCE", **common, kind="face_plane", subelement="Face5", name="BottomB")
    check(r.succeeded and len(doc.Objects) == n + 1, "reference adds exactly one object")
    doc.undo()
    check(doc.getObject("BottomB") is None and len(doc.Objects) == n, "one undo removes it")
    rows = payload(run(facade, "CAD.CONTEXT.WHERE_USED", assembly=asm.Name), "context_where_used")
    check(all(x["link"] != "BottomB" for x in rows["references"]), "and its link record with it")

    print("\n[11] Save, close, reopen")
    work = Path(tempfile.mkdtemp(prefix="foamcad_ctx_"))
    path = str(work / "Ctx.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    d2 = FoamApp.openDocument(path)
    f2 = make_facade(d2)
    wu = payload(run(f2, "CAD.CONTEXT.WHERE_USED", assembly="Assembly"), "context_where_used")
    names = {x["link"]: x["state"] for x in wu["references"]}
    check(names.get("TopB") == "current", f"TopB survives reopen as current ({names})")
    check(d2.getObject("TopB") is not None, "datum survives reopen")
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)

    print("\n[LIMIT] Face identity is a fingerprint (surface kind, normal, area 1e-6), not a persistent topological id (CR-03).")
    print("[LIMIT] The host part must be an App::Part in the same document; a sibling in another document is not referenced.")
    print("\n" + "=" * 72)
    print("RESULT: " + ("PASS" if not _failures else f"FAIL ({len(_failures)}): {_failures}"))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
