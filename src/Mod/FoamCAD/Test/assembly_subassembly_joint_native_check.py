"""Headless native check (BUG-060): joints whose connectors are sub-assemblies.

Root cause: a nested Assembly::AssemblyObject is its own native solve scope.
Its parent moves it as one rigid body; inside it, the solver keeps only joints
connected to a grounded component.  A Revolute between two child
sub-assemblies of an ungrounded sub-assembly was therefore dropped by the
solve (the rotating group stayed put) while the Offset2 pre-solve, finding
neither side grounded, moved Reference1 - the static group (pitch -45 -> 45).

The fix (facade): a sub-assembly's base component (Reference1) is grounded in
the sub-assembly's own frame before its first joint, and a connector on a
part inside a sub-assembly is rooted at that sub-assembly, so the whole group
moves rigidly.  Part 1 reproduces the stock behaviour with the native API and
shows the grounded sub-assembly solving correctly; part 2 drives the facade.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector
# Motor frame of the quadcopter probe: tilted 45 deg, axis along world -X.
FRAME = FoamApp.Placement(V(-75, 100, 100), FoamApp.Rotation(V(1, 0, 0), -45)
                          * FoamApp.Rotation(V(0, 1, 0), -90))


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def same(a, b, tol=1e-6):
    probe = (V(1, 2, 3), V(-4, 0.5, 7))
    return all((a.multVec(p) - b.multVec(p)).Length < tol for p in probe)


def world(obj):
    placement = obj.Placement
    parent = obj.getParentGeoFeatureGroup()
    while parent is not None:
        placement = parent.Placement * placement
        parent = parent.getParentGeoFeatureGroup()
    return placement


def turned_about_local_z(before, after, degrees):
    """after == before * Rz(+-degrees): same origin, same local Z, turned.

    The native joint applies Offset2 to part 2 inversely (a +90 deg value turns
    it -90 deg about the connector Z), so either sense is accepted here."""
    rel = before.inverse() * after
    axis, angle = rel.Rotation.Axis, rel.Rotation.Angle * 180.0 / 3.141592653589793
    signed = (angle if axis.z > 0 else -angle) % 360.0
    print("[INFO] relative motion: base=%s about local Z by %.9f deg" % (rel.Base, signed),
          flush=True)
    return (rel.Base.Length < 1e-6 and abs(abs(axis.z) - 1) < 1e-6
            and min(abs(signed - degrees), abs(signed - (360.0 - degrees))) < 1e-6)


def describe(p):
    return "pos=%s ypr=%s" % (tuple(round(v, 3) for v in p.Base),
                              tuple(round(v, 2) for v in p.Rotation.getYawPitchRoll()))


def native_part():
    """Stock API: Revolute between two sub-assemblies, drive 90 deg."""
    import JointObject
    import UtilsAssembly

    for grounded in (False, True):
        doc = FoamApp.newDocument("Bug060Native")
        try:
            def box(name, l, w, h):
                b = doc.addObject("Part::Box", name)
                b.Length, b.Width, b.Height = l, w, h
                return b

            def asm(name, parent=None):
                a = (parent.newObject if parent else doc.addObject)("Assembly::AssemblyObject", name)
                a.Type = "Assembly"
                a.newObject("Assembly::JointGroup", "Joints")
                return a

            def joint(owner, kind, r1, r2, name):
                j = UtilsAssembly.getJointGroup(owner).newObject("App::FeaturePython", name)
                JointObject.Joint(j, JointObject.JointTypes.index(kind))
                j.Proxy.setJointConnectors(j, [r1, r2])
                return j

            bulk, carrier, blade = box("Bulk", 10, 10, 10), box("Carrier", 6, 6, 4), box("Blade", 40, 4, 2)
            root = asm("Root")
            lb = root.newObject("App::Link", "L_Bulk")
            lb.LinkedObject = bulk
            mod = asm("Mod", root)
            sta, rot = asm("Static", mod), asm("Rotating", mod)
            sta.Placement = rot.Placement = FRAME
            sta.newObject("App::Link", "L_Carrier").LinkedObject = carrier
            lbl = rot.newObject("App::Link", "L_Blade")
            lbl.LinkedObject = blade
            lbl.Placement.Base = V(0, -2, 30)
            doc.recompute()
            g = UtilsAssembly.getJointGroup(root).newObject("App::FeaturePython", "Gnd")
            JointObject.GroundedJoint(g, lb)
            joint(root, "Fixed", [lb, ["", ""]], [mod, ["", ""]], "J_Mod")
            if grounded:
                g2 = UtilsAssembly.getJointGroup(mod).newObject("App::FeaturePython", "GndBase")
                JointObject.GroundedJoint(g2, sta)
            w_sta, w_rot = world(sta), world(rot)
            rev = joint(mod, "Revolute", [sta, ["", ""]], [rot, ["", ""]], "J_Rev")
            offset = FoamApp.Placement(rev.Offset2)
            offset.Rotation = FoamApp.Rotation(90, 0, 0)
            rev.Offset2 = offset
            doc.recompute()
            root.solve()
            a_sta, a_rot = world(sta), world(rot)
            if not grounded:
                print("[INFO] stock, ungrounded sub-assembly: Static %s -> %s; Rotating %s -> %s"
                      % (describe(w_sta), describe(a_sta), describe(w_rot), describe(a_rot)),
                      flush=True)
                print("[INFO] stock bug reproduced (static moved, rotating stayed): %s"
                      % (not same(a_sta, w_sta) and same(a_rot, w_rot)), flush=True)
            else:
                check("native: with the sub-assembly base grounded, Static stays (%s)"
                      % describe(a_sta), same(a_sta, w_sta))
                check("native: Rotating turns 90 deg about the motor axis (%s)" % describe(a_rot),
                      turned_about_local_z(w_rot, a_rot, 90))
        finally:
            FoamApp.closeDocument(doc.Name)


def facade_part():
    doc = FoamApp.newDocument("Bug060Facade")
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
                idempotency_key=f"bug060-{counter[0]}", params=params))
            if ok:
                assert result.succeeded, f"{operation}: {result.status.value}: {result.message}"
            return result

        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        deg = lambda v: Quantity(float(v), "deg")  # noqa: E731
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Bulk", length=mm(10), width=mm(10), height=mm(10))
        run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Carrier", radius=mm(5), height=mm(4))
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Blade", length=mm(40), width=mm(4), height=mm(2))
        run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Hub", radius=mm(3), height=mm(8))
        run("CAD.ASSEMBLY.CREATE", name="Root")
        run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Root", source="Bulk", name="L_Bulk")
        run("CAD.ASSEMBLY.GROUND", assembly="Root", target="L_Bulk")
        # The quadcopter tree: Root / Mod / {Static, Rotating}.
        run("CAD.ASSEMBLY.CREATE", name="Mod", parent="Root")
        for sub in ("Static", "Rotating"):
            run("CAD.ASSEMBLY.CREATE", name=sub, parent="Mod")
            run("CAD.ASSEMBLY.PLACE", target=sub, position=[mm(-75), mm(100), mm(100)],
                rotation=deg(-90), axis="Y")
            run("CAD.ASSEMBLY.PLACE", target=sub, rotation=deg(-45), axis="X", relative_rotation=True)
        run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Static", source="Carrier", name="L_Carrier")
        run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Rotating", source="Blade", name="L_Blade",
            position=[mm(0), mm(-2), mm(30)])
        sta, rot, blade = (doc.getObject(n) for n in ("Static", "Rotating", "L_Blade"))
        check("sub-assemblies sit in the tilted motor frame", same(world(sta), FRAME))

        made = run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Root", joint_type="Fixed",
                   reference1="L_Bulk", reference2="Mod", keep_position=True, name="J_Mod")
        check("a sub-assembly is accepted as a joint reference", made.succeeded)
        w_sta, w_rot, w_blade = world(sta), world(rot), world(blade)
        made = run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Mod", joint_type="Revolute",
                   reference1="Static", reference2="Rotating", keep_position=True, name="J_Rev")
        payload = next(a.payload for a in made.artifacts if a.kind == "assembly_operation")
        check("the sub-assembly's base component is grounded in its own frame (%s)"
              % payload.get("grounded"), payload.get("grounded") == "Static")
        run("CAD.ASSEMBLY.SOLVE", assembly="Root")
        check("keep_position leaves both groups where they were",
              same(world(sta), w_sta) and same(world(rot), w_rot))
        run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Mod", joint="J_Rev", rotation=deg(90))
        run("CAD.ASSEMBLY.SOLVE", assembly="Root")
        check("driving 90 deg leaves the static group alone (%s)" % describe(world(sta)),
              same(world(sta), w_sta))
        check("driving 90 deg turns the rotating group exactly 90 deg about the motor axis (%s)"
              % describe(world(rot)), turned_about_local_z(w_rot, world(rot), 90))
        check("the blade inside it turns with it (rigid body)",
              same(w_rot.inverse() * w_blade, world(rot).inverse() * world(blade))
              and not same(world(blade), w_blade))

        # A part inside a sub-assembly: the whole sub-assembly moves rigidly.
        run("CAD.ASSEMBLY.CREATE", name="Sub2", parent="Root")
        run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Sub2", source="Hub", name="L_Hub",
            position=[mm(30), mm(0), mm(0)])
        run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Sub2", source="Blade", name="L_Blade2",
            position=[mm(30), mm(-2), mm(8)])
        hub, blade2, sub2 = (doc.getObject(n) for n in ("L_Hub", "L_Blade2", "Sub2"))
        local_hub, local_blade = FoamApp.Placement(hub.Placement), FoamApp.Placement(blade2.Placement)
        made = run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Root", joint_type="Revolute",
                   reference1="L_Bulk", reference2="Root.Sub2.L_Hub.Face2", keep_position=True,
                   name="J_Hub")
        joint = doc.getObject(made.created[0].identifier) if made.created else None
        joint = joint if joint is not None and hasattr(joint, "Reference2") else next(
            o for o in doc.Objects if o.Label == "J_Hub")
        ref = joint.Reference2
        check("a face picked inside a sub-assembly is rooted at it (%s, %s)" % (ref[0].Name, ref[1]),
              ref[0] is sub2 and ref[1][0] == "L_Hub.Face2")
        hub_axis = world(hub).Rotation.multVec(V(0, 0, 1))
        hub_top = world(hub).multVec(V(0, 0, 8))
        w_blade2 = world(blade2)
        run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Root", joint="J_Hub", rotation=deg(45))
        run("CAD.ASSEMBLY.SOLVE", assembly="Root")
        check("the sub-assembly turns as one body: its parts keep their local poses",
              same(hub.Placement, local_hub) and same(blade2.Placement, local_blade))
        check("it turns 45 deg about the picked hub face's axis",
              (world(hub).multVec(V(0, 0, 8)) - hub_top).Length < 1e-6
              and (world(hub).Rotation.multVec(V(0, 0, 1)) - hub_axis).Length < 1e-6
              and abs(abs((w_blade2.inverse() * world(blade2)).Rotation.Angle) * 180 / 3.141592653589793
                      - 45) < 1e-6)
        check("the static motor group is still where it was", same(world(sta), w_sta))

        # Still refused, each with the reason.
        cases = (
            ("both connectors in one sub-assembly",
             dict(assembly="Root", reference1="L_Carrier", reference2="L_Blade"),
             "inside sub-assembly Mod"),
            ("a face on a sub-assembly itself",
             dict(assembly="Root", reference1="L_Bulk", reference2="Sub2.Face1"),
             "has no faces of its own"),
            ("an object outside the assembly",
             dict(assembly="Mod", reference1="Static", reference2="L_Bulk"),
             "is not inside assembly Mod"),
            ("the joint's own assembly",
             dict(assembly="Mod", reference1="Static", reference2="Mod"),
             "joint's own assembly"),
        )
        for label, params, needle in cases:
            refused = run("CAD.ASSEMBLY.JOINT.CREATE", ok=False, joint_type="Fixed", **params)
            check("refused: %s (%s)" % (label, refused.message),
                  not refused.succeeded and needle in refused.message)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    native_part()
    facade_part()
    print("SUBASSEMBLY JOINT: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
