"""Headless native check, wave D3: joint suppress / multi-edit, Fix/Float, flexible
sub-assemblies, drag-solve with collisions, mass roll-up, per-part configuration states
and independent-copy auto-naming (AS-2, AS-3, AS-6, AS-7, AS-9).

Run through ``Distribution/run_checks.py --filter assembly_d3``; ``D3_USE_SRC=1`` develops
against ``src/`` instead of the build copy.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if os.environ.get("D3_USE_SRC") == "1":
    for _name in [m for m in sys.modules if m == "foamcad" or m.startswith("foamcad.")]:
        del sys.modules[_name]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if os.environ.get("D3_USE_SRC") == "1":
    sys.path.remove(str(HERE))
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def main():
    doc = FoamApp.newDocument("AssemblyD3")
    try:
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        counter = [0]

        def run(operation, ok=True, **params):
            counter[0] += 1
            result = facade.execute(Command(
                command_id=operation, actor=Actor.USER, source=Source.API,
                expected_revision=graph.head,
                idempotency_key=f"d3-{counter[0]}", params=params))
            if ok:
                assert result.succeeded, f"{operation}: {result.status.value}: {result.message}"
            return result

        def payload(result, operation):
            return next(a.payload for a in result.artifacts
                        if a.kind == "assembly_operation" and a.payload.get("operation") == operation)

        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        deg = lambda v: Quantity(float(v), "deg")  # noqa: E731
        for name, size in (("Base", dict(length=mm(20), width=mm(20), height=mm(5))),
                           ("Arm", dict(length=mm(4), width=mm(4), height=mm(10))),
                           ("Obstacle", dict(length=mm(4), width=mm(4), height=mm(4)))):
            run("CAD.PRIMITIVE.CREATE", kind="box", name=name, **size)
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        links = [c.identifier for c in run(
            "CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm,
            sources=[{"object": "Base", "name": "L_Base"}, {"object": "Arm", "name": "L_Arm"},
                     {"object": "Obstacle", "name": "L_Obstacle"}]).created]
        base, arm, obstacle = (doc.getObject(n) for n in links)
        run("CAD.ASSEMBLY.PLACE", target=arm.Name, position=[mm(8), mm(8), mm(5)])
        run("CAD.ASSEMBLY.PLACE", target=obstacle.Name, position=[mm(8), mm(8), mm(30)])
        doc.UndoMode = 1

        def one_step(before):
            """Exactly one undo entry was added (the stack is capped, so compare the overlap)."""
            after = list(doc.UndoNames)
            keep = min(len(before), len(after) - 1)
            return after[1:1 + keep] == before[:keep] and len(after) == min(len(before) + 1, len(after))

        # --- Fix / Float (R3-B6) --------------------------------------------------
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=base.Name)
        def grounded():
            group = next(m for m in doc.getObject(asm).Group if m.TypeId == "Assembly::JointGroup")
            return [j for j in group.Group if getattr(j, "ObjectToGround", None) is base]

        check("ground (fix) creates one GroundedJoint", len(grounded()) == 1)
        undo_before = list(doc.UndoNames)
        again = run("CAD.ASSEMBLY.GROUND", assembly=asm, target=base.Name)
        # OD-10: Insert grounds the first part, so grounding it again is a no-op note, not a refusal
        check("fixing an already grounded component is a no-op (no joint, no undo step)",
              "already grounded" in again.message and len(grounded()) == 1
              and list(doc.UndoNames) == undo_before
              and any(a.kind == "no_change" for a in again.artifacts))
        floated = run("CAD.ASSEMBLY.GROUND", assembly=asm, target=base.Name, mode="float")
        check("mode=float removes the GroundedJoint (%s)" % floated.status.value, not grounded())
        check("floating the only grounded part warns", any("no component is grounded" in w
                                                          for w in floated.warnings))
        nothing = run("CAD.ASSEMBLY.GROUND", ok=False, assembly=asm, target=base.Name, mode="float")
        check("floating a component that is not grounded is refused with a reason",
              not nothing.succeeded and "not grounded" in nothing.message)
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=base.Name, mode="toggle")
        check("mode=toggle grounds a floating component", len(grounded()) == 1)
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=base.Name, mode="toggle")
        check("mode=toggle floats a grounded component", not grounded())
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=base.Name)
        bad = run("CAD.ASSEMBLY.GROUND", ok=False, assembly=asm, target=base.Name, mode="sideways")
        check("an unknown ground mode is refused", not bad.succeeded)

        # --- joints: suppress and multi-edit (R3-B2) -------------------------------
        slide = run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, joint_type="Slider",
                    reference1=base.Name, reference2=arm.Name, name="J_slide",
                    keep_position=True).created[0].identifier
        pin = run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, joint_type="Fixed",
                  reference1=base.Name, reference2=obstacle.Name, name="J_pin",
                  keep_position=True).created[0].identifier
        j_slide, j_pin = doc.getObject(slide), doc.getObject(pin)
        check("assembly with a slider and a fixed joint solves",
              run("CAD.ASSEMBLY.SOLVE", assembly=asm).succeeded)

        # --- drag-solve (R3-m16, R1-m97) -------------------------------------------
        z0 = arm.Placement.Base.z
        sideways = run("CAD.ASSEMBLY.DRAG", assembly=asm, target=arm.Name,
                       translation=[mm(10), mm(0), mm(0)])
        info = payload(sideways, "drag")
        check("dragging across the slider axis is pulled back by the joint (x %.3f)"
              % info["position_mm"][0],
              abs(info["position_mm"][0] - 8) < 1e-6 and info["solver_code"] == 0 and not info["would_move"])
        # PLAN-027 D3 (f201d41351): a committed drag that moves nothing is refused, not an empty undo step
        held = run("CAD.ASSEMBLY.DRAG", ok=False, assembly=asm, target=arm.Name,
                   translation=[mm(10), mm(0), mm(0)], commit=True)
        check("committing a drag the joint holds is refused and leaves the part (x %.3f): %s"
              % (arm.Placement.Base.x, held.message),
              not held.succeeded and "did not move" in held.message
              and abs(arm.Placement.Base.x - 8) < 1e-6)
        preview = run("CAD.ASSEMBLY.DRAG", assembly=asm, target=arm.Name,
                      translation=[mm(0), mm(0), mm(6)])
        pv = payload(preview, "drag")
        check("a drag without commit leaves the document as it was (z %.3f)" % arm.Placement.Base.z,
              abs(arm.Placement.Base.z - z0) < 1e-9 and not pv["committed"]
              and abs(pv["position_mm"][2] - (z0 + 6)) < 1e-4)
        before_undo = list(doc.UndoNames)
        moved = run("CAD.ASSEMBLY.DRAG", assembly=asm, target=arm.Name,
                    translation=[mm(0), mm(0), mm(6)], commit=True)
        check("a committed drag moves the part along the slider in one undo step (z %.3f)"
              % arm.Placement.Base.z,
              abs(arm.Placement.Base.z - (z0 + 6)) < 1e-4
              and one_step(before_undo)
              and doc.UndoNames[0].endswith("Drag") and not payload(moved, "drag")["collisions"])
        doc.undo()
        check("one undo returns the part", abs(arm.Placement.Base.z - z0) < 1e-4)
        hit = payload(run("CAD.ASSEMBLY.DRAG", assembly=asm, target=arm.Name,
                          translation=[mm(0), mm(0), mm(22)]), "drag")
        check("a drag into the obstacle reports the collision (%s)" % hit["collisions"],
              len(hit["collisions"]) >= 1 and hit["collisions"][0]["other"] == obstacle.Name
              or any(obstacle.Name in c["other"] or c["other"] for c in hit["collisions"]))
        stopped = payload(run("CAD.ASSEMBLY.DRAG", assembly=asm, target=arm.Name,
                              translation=[mm(0), mm(0), mm(22)], stop_at_collision=True,
                              commit=True), "drag")
        zstop = arm.Placement.Base.z
        check("stop_at_collision stops at the last clear pose (z %.3f, expected about 20)" % zstop,
              19.8 < zstop <= 20.0 + 1e-6 and not stopped["collisions"] and stopped["reached"] < 1.0)
        run("CAD.ASSEMBLY.DRAG", assembly=asm, target=arm.Name, translation=[mm(0), mm(0), mm(-(zstop - z0))],
            commit=True)
        empty = run("CAD.ASSEMBLY.DRAG", ok=False, assembly=asm, target=arm.Name)
        check("a drag with no translation or rotation is refused", not empty.succeeded)
        run("CAD.ASSEMBLY.DRAG", assembly=asm, target=arm.Name, rotation=deg(30), axis="Z", commit=False)
        check("a rotation preview leaves the pose alone",
              abs(arm.Placement.Rotation.Angle) < 1e-9)

        revisions, undos = len(graph), list(doc.UndoNames)
        sup = run("CAD.ASSEMBLY.JOINT.EDIT", assembly=asm, joints=[slide, pin], suppressed=True)
        check("multi-edit suppresses both joints in one revision and one undo step "
              "(revisions +%d)" % (len(graph) - revisions),
              j_slide.Suppressed and j_pin.Suppressed and len(graph) == revisions + 1
              and one_step(undos)
              and doc.UndoNames[0].endswith("Joint Edit"))
        doc.undo()
        check("one undo re-enables both joints", not j_slide.Suppressed and not j_pin.Suppressed)
        doc.redo()
        check("redo suppresses them again", j_slide.Suppressed and j_pin.Suppressed)
        run("CAD.ASSEMBLY.DRAG", assembly=asm, target=arm.Name,
            translation=[mm(10), mm(0), mm(0)], commit=True)
        check("a suppressed joint no longer holds the part (x %.3f)" % arm.Placement.Base.x,
              abs(arm.Placement.Base.x - 18) < 1e-4)
        run("CAD.ASSEMBLY.DRAG", assembly=asm, target=arm.Name,
            translation=[mm(-10), mm(0), mm(0)], commit=True)
        run("CAD.ASSEMBLY.JOINT.EDIT", assembly=asm, joint=slide, suppressed=False)
        check("single edit re-enables one joint", not j_slide.Suppressed and j_pin.Suppressed)
        mixed = run("CAD.ASSEMBLY.JOINT.EDIT", ok=False, assembly=asm, joints=[slide], joint=pin)
        check("joints cannot be combined with joint (refused, nothing changed)",
              not mixed.succeeded and not j_slide.Suppressed)
        badtype = run("CAD.ASSEMBLY.JOINT.EDIT", ok=False, assembly=asm, joints=[slide, pin],
                      angle_min=deg(5))
        check("a multi-edit value one joint cannot take refuses the whole edit",
              not badtype.succeeded and j_pin.Suppressed)
        run("CAD.ASSEMBLY.JOINT.EDIT", assembly=asm, joints=[pin], suppressed=False)

        # --- flexible sub-assembly (R3-m18) ----------------------------------------
        sub = run("CAD.ASSEMBLY.CREATE", name="Sub").created[0].identifier
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Inner", length=mm(3), width=mm(3), height=mm(3))
        run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=sub, source="Inner", name="L_Inner")
        sub_link = doc.getObject(run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm, source=sub,
                                     name="L_Sub").created[0].identifier)
        check("a sub-assembly occurrence starts rigid", sub_link.Rigid is True)
        run("CAD.ASSEMBLY.FLEXIBLE", assembly=asm, target=sub_link.Name)
        check("FLEXIBLE makes it flexible", sub_link.Rigid is False)
        run("CAD.ASSEMBLY.FLEXIBLE", assembly=asm, target=sub_link.Name, flexible=False)
        check("flexible=false makes it rigid again", sub_link.Rigid is True)
        run("CAD.ASSEMBLY.FLEXIBLE", assembly=asm, targets=[sub_link.Name])
        check("targets= frees several occurrences in one op", sub_link.Rigid is False)
        run("CAD.ASSEMBLY.FLEXIBLE", assembly=asm, targets=[sub_link.Name], flexible=False)
        none = run("CAD.ASSEMBLY.FLEXIBLE", ok=False, assembly=asm)
        check("FLEXIBLE without target or targets is refused", not none.succeeded)
        wrong = run("CAD.ASSEMBLY.FLEXIBLE", ok=False, assembly=asm, target=arm.Name)
        check("a plain part occurrence is refused with a hint",
              not wrong.succeeded and "sub-assembly" in wrong.message)

        # --- mass roll-up (R3-m38) -------------------------------------------------
        from foamcad.cad import materials
        brass_density = materials.density_of("Brass")
        run("CAD.PART.METADATA.SET", objects=["Base"], material="Brass")
        mass = run("CAD.ASSEMBLY.MASS", assembly=asm, densities={"Arm": 7850})
        rows = {r["source"]: r for r in next(a.payload for a in mass.artifacts
                                             if a.kind == "assembly_mass")["rows"]}
        report = next(a.payload for a in mass.artifacts if a.kind == "assembly_mass")
        check("the base weighs its stock material card (%s kg/m3)" % round(brass_density),
              abs(rows["Base"]["mass_kg"] - 2000 * brass_density * 1e-9) < 1e-9
              and rows["Base"]["density_source"] == "library:metals_brass")  # PLAN-034 R4b: the library id
        check("a per-name override sets the arm's density",
              abs(rows["Arm"]["mass_kg"] - 160 * 7850e-9) < 1e-9
              and rows["Arm"]["density_source"].startswith("override:"))
        check("a part with no material or density is listed unweighted and warned",
              rows["Obstacle"]["mass_kg"] is None and report["unweighted"] == ["L_Obstacle", "L_Inner"]
              and any("no density" in w for w in mass.warnings))
        expected = 2000 * brass_density * 1e-9 + 160 * 7850e-9
        check("the total is the sum over weighted parts (%.6f kg)" % report["total_mass_kg"],
              abs(report["total_mass_kg"] - expected) < 1e-8 and report["weighted_parts"] == 2)
        filled = next(a.payload for a in run("CAD.ASSEMBLY.MASS", assembly=asm, density="1000 kg/m3",
                                             densities={"Arm": 7850}).artifacts
                      if a.kind == "assembly_mass")
        check("a default density weighs the rest and clears the unweighted list",
              filled["unweighted"] == [] and filled["weighted_parts"] == 4
              and filled["center_of_mass_mm"] is not None)

        # --- per-part configuration states (R3-m30, R3-m31) -------------------------
        run("CAD.APPEARANCE.SET", objects=["Arm"], color="#ff0000", transparency=10)
        run("CAD.ASSEMBLY.CONFIG.SAVE", assembly=asm, name="Review", states=["joints", "appearance"])
        listed = next(a.payload for a in run("CAD.ASSEMBLY.CONFIG.LIST", assembly=asm).artifacts
                      if a.kind == "assembly_configurations")
        check("the configuration lists the states it recorded",
              listed["configurations"][0]["states"] == ["joints", "appearance"])
        run("CAD.APPEARANCE.SET", objects=["Arm"], color="#0000ff", transparency=60)
        run("CAD.ASSEMBLY.JOINT.EDIT", assembly=asm, joint=slide, suppressed=True)
        run("CAD.ASSEMBLY.CONFIG.APPLY", assembly=asm, name="Review")
        arm_def = doc.getObject("Arm")
        check("applying the configuration restores the appearance",
              tuple(round(c, 2) for c in arm_def.FoamCADColor[:3]) == (1.0, 0.0, 0.0)
              and arm_def.FoamCADTransparency == 10)
        check("applying the configuration restores joint suppression", not j_slide.Suppressed)
        plain = run("CAD.ASSEMBLY.CONFIG.SAVE", ok=False, assembly=asm, name="Bad", states=["dimensions"])
        check("an unknown state kind is refused", not plain.succeeded and "states" in plain.message)

        # --- AS-10: in-context references in an assembly that is moved and turned ----
        import Part
        def part_with_box(name, size):
            holder = doc.addObject("App::Part", name)
            shape = doc.addObject("Part::Feature", "Shape" + name)
            shape.Shape = Part.makeBox(*size)
            holder.addObject(shape)
            return holder
        def rotation(axis, angle):
            return FoamApp.Rotation(FoamApp.Vector(*axis), angle)
        host_part = part_with_box("CtxHost", (10, 10, 10))
        sib_part = part_with_box("CtxSib", (20, 20, 10))
        casm = doc.getObject(run("CAD.ASSEMBLY.CREATE", name="CtxAsm").created[0].identifier)
        host = doc.getObject(run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=casm.Name, source=host_part.Name,
                                 name="CH").created[0].identifier)
        sib = doc.getObject(run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=casm.Name, source=sib_part.Name,
                                name="CS").created[0].identifier)
        casm.Placement = FoamApp.Placement(FoamApp.Vector(100, 50, 20), rotation((0, 0, 1), 40))
        host.Placement = FoamApp.Placement(FoamApp.Vector(5, 0, 0), rotation((0, 1, 0), 90))
        sib.Placement = FoamApp.Placement(FoamApp.Vector(50, 10, 0), rotation((1, 0, 0), 30))
        doc.recompute()

        def sibling_top_plane():
            face = Part.getShape(sib, "ShapeCtxSib.Face6", needSubElement=True)
            frame = casm.Placement
            return frame.multVec(face.CenterOfMass), frame.Rotation.multVec(face.normalAt(0, 0))

        run("CAD.CONTEXT.REFERENCE", assembly=casm.Name, host="CH", sibling="CS", object="ShapeCtxSib",
            kind="face_plane", subelement="Face6", name="CtxTop")
        datum = doc.getObject("CtxTop")
        def distance_to_sibling_plane():
            point, normal = sibling_top_plane()
            at = (casm.Placement * host.Placement * datum.Placement).Base
            return abs((at - point).dot(normal))
        check("the copied plane lies on the sibling face in world space (%.2e mm)"
              % distance_to_sibling_plane(), distance_to_sibling_plane() < 1e-5)
        sib.Placement = FoamApp.Placement(FoamApp.Vector(60, 25, 3), rotation((0, 1, 0), 15))
        doc.recompute()
        def where_used():
            return next(a.payload for a in run("CAD.CONTEXT.WHERE_USED", assembly=casm.Name).artifacts
                        if a.kind == "context_where_used")["references"]
        def states():
            return [r["state"] for r in where_used()]
        check("a moved sibling in a moved assembly reads stale, not missing (%s)" % states(),
              states() == ["stale"])
        run("CAD.CONTEXT.UPDATE", assembly=casm.Name, host="CH", names=[where_used()[0]["link"]])
        check("Update Selected follows the moved sibling (%s, %.2e mm)"
              % (states(), distance_to_sibling_plane()),
              states() == ["current"] and distance_to_sibling_plane() < 1e-5)

        # --- independent copy auto-name (R3-B9) --------------------------------------
        first = run("CAD.ASSEMBLY.COPY.INDEPENDENT", assembly=asm, targets=[arm.Name])
        second = run("CAD.ASSEMBLY.COPY.INDEPENDENT", assembly=asm, targets=[arm.Name])
        labels = [doc.getObject(c.identifier).Label for c in first.created + second.created
                  if hasattr(doc.getObject(c.identifier), "LinkedObject")]
        defs = [o.Label for o in doc.Objects if o.Label.startswith("Arm independent")]
        check("two independent copies get distinct auto-names (%s)" % defs,
              len(labels) == 2 and len(set(defs)) == len(defs) >= 2)
        named = run("CAD.ASSEMBLY.COPY.INDEPENDENT", assembly=asm, targets=[arm.Name], name="Pin copy")
        check("a chosen name labels the copy",
              any(o.Label == "Pin copy" for o in doc.Objects))
        many = run("CAD.ASSEMBLY.COPY.INDEPENDENT", ok=False, assembly=asm,
                   targets=[arm.Name, base.Name], name="X")
        check("a custom name for several occurrences is refused", not many.succeeded)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("ASSEMBLY D3: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
