# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q07 qualification subset: mechanism DOF, redundancy, conflicts, limits, 20-part timing (CR-19).

Plan III.7, Q07: "20-part mechanism, rigid/flexible nested assembly, limit and conflicting
mates -> correct motion/grounding/DOF or declared solver limit; offending relations
highlighted".  Headless half: every case is built through the facade on the native
Assembly workbench and judged by CAD.ASSEMBLY.DOF / CAD.ASSEMBLY.SOLVE:

  * a planar 4-bar linkage of four native Revolute joints: 1 DOF, each moving link 1 DOF;
  * a fully fixed set: 0 DOF, fully constrained;
  * an extra identical Fixed joint: reported redundant (over_constrained_redundant), the
    solve still succeeds;
  * two Distance joints with different values on the same faces: inconsistent, both named,
    and SOLVE fails naming them; the native solver itself refuses too (-7, BUG-5031);
  * per-type single-joint DOF against the native solver (the relation model is checked
    against what the native solver does with the same joint);
  * Slider limit mate listed with its state; the nested assembly scope;
  * a 20-part chain with separated insert / joint / solve / diagnose timings.

Judged by [PASS]/[FAIL] lines.  FOAMCAD_Q07_OUT=<file> also writes the recorded numbers.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
_failures: list = []
_numbers: dict = {}


def check(ok, description, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", description, (" -- %s" % detail) if detail else ""))
    if not ok:
        _failures.append(description)
    return ok


class Session:
    def __init__(self, tag):
        self.doc = FoamApp.newDocument("q07_" + tag)
        graph = RevisionGraph(root_actor="user")
        self.graph = graph
        self.facade = Facade(graph=graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)
        self.n = 0

    def run(self, op, ok=True, **params):
        self.n += 1
        result = self.facade.execute(Command(
            command_id=op, actor=Actor.USER, source=Source.API,
            expected_revision=self.graph.head, idempotency_key="q07-%d" % self.n, params=params))
        if result.succeeded != ok:
            raise AssertionError("%s: expected success=%s, got %s: %s"
                                 % (op, ok, result.status.value, result.message))
        return result

    def payload(self, result, operation):
        return next(a.payload for a in result.artifacts
                    if a.kind == "assembly_operation" and a.payload["operation"] == operation)

    def dof(self, asm):
        return self.payload(self.run("CAD.ASSEMBLY.DOF", assembly=asm), "dof")

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def bar(doc, name, length, base, angle):
    """A link with two pin cylinders (axis z) at x=0 and x=length."""
    obj = doc.addObject("Part::Feature", name)
    box = Part.makeBox(length, 2, 2, V(0, -1, -1))
    pins = [Part.makeCylinder(1.5, 4, V(x, 0, -2)) for x in (0, length)]
    obj.Shape = Part.makeCompound([box] + pins)
    obj.Placement = FoamApp.Placement(V(*base), FoamApp.Rotation(V(0, 0, 1), angle))
    return obj


PIN_A, PIN_B = 7, 10   # lateral face of the pin cylinders at x=0 / x=length


def make_assembly(s, name, parts, ground):
    asm = s.run("CAD.ASSEMBLY.CREATE", name=name).created[0].identifier
    links = {}
    for part in parts:
        links[part.Name] = s.run("CAD.ASSEMBLY.INSERT", assembly=asm, source=part.Name,
                                 name="L" + part.Name).created[0].identifier
        s.doc.getObject(links[part.Name]).Placement = part.Placement
    s.run("CAD.ASSEMBLY.GROUND", assembly=asm, target=links[ground.Name])
    return asm, links


def hinge(s, asm, name, a, face_a, b, face_b, **extra):
    return s.run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, name=name, joint_type="Revolute",
                 reference1="%s.Face%d" % (a, face_a), reference2="%s.Face%d" % (b, face_b),
                 keep_position=True, **extra)


def scenario_four_bar():
    print("[4-bar] planar linkage, four native Revolute joints, ground link fixed")
    s = Session("fourbar")
    th, crank = 100.0, 60.0
    a, d = V(0, 0, 0), V(40, 0, 0)
    b = V(10 * math.cos(math.radians(crank)), 10 * math.sin(math.radians(crank)), 0)
    c = V(d.x + 25 * math.cos(math.radians(th)), 25 * math.sin(math.radians(th)), 0)
    cb = c - b
    parts = [bar(s.doc, "G", 40, (0, 0, 0), 0), bar(s.doc, "Crank", 10, (0, 0, 0), crank),
             bar(s.doc, "Coupler", cb.Length, (b.x, b.y, 0), math.degrees(math.atan2(cb.y, cb.x))),
             bar(s.doc, "Rocker", 25, (40, 0, 0), th)]
    s.doc.recompute()
    asm, L = make_assembly(s, "FourBar", parts, parts[0])
    hinge(s, asm, "JA", L["G"], PIN_A, L["Crank"], PIN_A)
    hinge(s, asm, "JB", L["Crank"], PIN_B, L["Coupler"], PIN_A)
    hinge(s, asm, "JC", L["Coupler"], PIN_B, L["Rocker"], PIN_B)
    hinge(s, asm, "JD", L["G"], PIN_B, L["Rocker"], PIN_A)
    report = s.dof(asm)
    check(report["dof"] == 1 and report["dof_exact"], "4-bar linkage reports exactly 1 DOF",
          "dof=%s exact=%s" % (report["dof"], report["dof_exact"]))
    check(report["classification"] == "under_constrained", "4-bar is classified under-constrained",
          report["classification"])
    moving = {report["per_body"][L[n]]["dof"] for n in ("Crank", "Coupler", "Rocker")}
    check(moving == {1} and report["per_body"][L["G"]]["state"] == "grounded",
          "each moving link has 1 DOF and the ground link is grounded", str(moving))
    check(report["pose_satisfied"], "native joints leave the 4-bar closed at its authored pose")
    check(report["redundant_equations"] == 3,
          "planar loop of spatial hinges shows 3 benign redundant equations",
          str(report["redundant_equations"]))
    before = {n: tuple(s.doc.getObject(L[n]).Placement.Base) for n in L}
    solved = s.run("CAD.ASSEMBLY.SOLVE", assembly=asm)
    after = {n: tuple(s.doc.getObject(L[n]).Placement.Base) for n in L}
    check(all(max(abs(x - y) for x, y in zip(before[n], after[n])) < 1e-6 for n in L),
          "native solve keeps the closed linkage in place")
    timing = s.payload(solved, "solve")["timings_ms"]
    _numbers["four_bar"] = {"dof": report["dof"], "native_solve_ms": timing,
                            "report_timings_ms": report["timings_ms"]}
    s.close()


def box(doc, name, size, base):
    obj = doc.addObject("Part::Box", name)
    obj.Length, obj.Width, obj.Height = size
    obj.Placement = FoamApp.Placement(V(*base), FoamApp.Rotation())
    return obj


def scenario_fixed_and_redundant():
    print("[fixed] fully fixed set, then an identical extra mate")
    s = Session("fixed")
    parts = [box(s.doc, "Base", (20, 20, 5), (0, 0, 0)), box(s.doc, "Mid", (10, 10, 5), (5, 5, 5)),
             box(s.doc, "Top", (6, 6, 5), (7, 7, 10))]
    s.doc.recompute()
    asm, L = make_assembly(s, "Fixed", parts, parts[0])
    for name, a, b in (("F1", "Base", "Mid"), ("F2", "Mid", "Top")):
        s.run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, name=name, joint_type="Fixed",
              reference1=L[a], reference2=L[b], keep_position=True)
    report = s.dof(asm)
    check(report["dof"] == 0 and report["classification"] == "fully_constrained",
          "fixed set: 0 DOF, fully constrained", "%s / %s" % (report["dof"], report["classification"]))
    check(all(v["dof"] == 0 for v in report["per_body"].values()), "every occurrence has 0 DOF")
    s.run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, name="F2dup", joint_type="Fixed",
          reference1=L["Mid"], reference2=L["Top"], keep_position=True)
    report = s.dof(asm)
    check(report["classification"] == "over_constrained_redundant" and report["dof"] == 0,
          "added identical mate is reported redundant, not failed", report["classification"])
    check([r["joint"] for r in report["redundant_joints"]] == ["F2dup"]
          and report["conflicting_joints"] == [],
          "the redundant mate is named; nothing is called conflicting",
          str(report["redundant_joints"]))
    solved = s.run("CAD.ASSEMBLY.SOLVE", assembly=asm)
    check(solved.succeeded, "solve still succeeds with a redundant mate")
    s.close()


def scenario_conflict():
    print("[conflict] two different Distance values between the same faces")
    s = Session("conflict")
    parts = [box(s.doc, "X", (10, 10, 10), (0, 0, 0)), box(s.doc, "Y", (10, 10, 10), (0, 0, 50))]
    s.doc.recompute()
    asm, L = make_assembly(s, "Conflict", parts, parts[0])
    s.run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, name="D1", joint_type="Distance",
          reference1=L["X"] + ".Face6", reference2=L["Y"] + ".Face5", distance=Quantity(10, "mm"))
    report = s.dof(asm)
    check(report["classification"] == "under_constrained" and report["dof"] == 3
          and report["pose_satisfied"],
          "one plane-plane Distance leaves 3 DOF and is satisfied after the native solve",
          "dof=%s pose_satisfied=%s" % (report["dof"], report["pose_satisfied"]))
    refused = s.run("CAD.ASSEMBLY.JOINT.CREATE", ok=False, assembly=asm, name="D2", joint_type="Distance",
                    reference1=L["X"] + ".Face6", reference2=L["Y"] + ".Face5", distance=Quantity(20, "mm"))
    check("D2 cannot hold together with D1" in refused.message, "BUG-4991: creating the conflict is refused", refused.message)
    # a file from before that rule, or the native commands, can still hold one
    s.run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, name="D2", joint_type="Distance",
          reference1=L["X"] + ".Face6", reference2=L["Y"] + ".Face5", distance=Quantity(10, "mm"))
    s.doc.getObjectsByLabel("D2")[0].Distance = 20
    report = s.dof(asm)
    check(report["classification"] == "inconsistent", "conflicting Distance is inconsistent",
          report["classification"])
    check(sorted(report["conflicting_joints"]) == ["D1", "D2"],
          "both conflicting joints are named", str(report["conflicting_joints"]))
    check("D1" in report["message"] and "D2" in report["message"], "message names them",
          report["message"])
    failed = s.run("CAD.ASSEMBLY.SOLVE", ok=False, assembly=asm)
    check("D1" in failed.message and "D2" in failed.message,
          "SOLVE failure names the conflicting mates", failed.message)
    native = next(a.payload for a in failed.artifacts if a.kind == "assembly_operation")
    check(native["code"] == -7, "the native solver itself says that a joint is not held (-7)",
          str(native["code"]))
    s.close()


def scenario_types_against_native():
    print("[types] single joint to a grounded box: DOF per native joint type")
    expected = {"Fixed": 0, "Revolute": 1, "Cylindrical": 2, "Slider": 1, "Ball": 3,
                "Parallel": 4, "Perpendicular": 5, "Angle": 5}
    table = {}
    for kind, want in expected.items():
        s = Session("t" + kind)
        parts = [box(s.doc, "A", (10, 10, 10), (0, 0, 0)), box(s.doc, "B", (10, 10, 10), (30, 5, 7))]
        s.doc.recompute()
        asm, L = make_assembly(s, "T" + kind, parts, parts[0])
        extra = {"angle": Quantity(40, "deg")} if kind == "Angle" else {}
        s.run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, name="J", joint_type=kind,
              reference1=L["A"] + ".Face6", reference2=L["B"] + ".Face5", **extra)
        report = s.dof(asm)
        table[kind] = report["dof"]
        check(report["dof"] == want and report["pose_satisfied"] and report["dof_exact"],
              "%s: DOF %s and the relation holds at the native solver's pose" % (kind, want),
              "got %s satisfied=%s" % (report["dof"], report["pose_satisfied"]))
        s.close()
    _numbers["single_joint_dof"] = table


def scenario_limits_and_nesting():
    print("[limits] Slider limit mate listed with its state; nested assembly scope")
    s = Session("limits")
    parts = [box(s.doc, "A", (10, 10, 10), (0, 0, 0)), box(s.doc, "B", (10, 10, 10), (0, 0, 10))]
    s.doc.recompute()
    asm, L = make_assembly(s, "Lim", parts, parts[0])
    s.run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, name="Sl", joint_type="Slider",
          reference1=L["A"] + ".Face6", reference2=L["B"] + ".Face5")
    s.run("CAD.ASSEMBLY.JOINT.EDIT", assembly=asm, joint="Sl", length_min=Quantity(-5, "mm"),
          length_max=Quantity(5, "mm"))
    report = s.dof(asm)
    mates = report["limit_mates"]
    check(len(mates) == 1 and (mates[0]["min"], mates[0]["max"]) == (-5.0, 5.0)
          and report["dof"] == 1 and mates[0]["state"] in ("inside", "at_min", "at_max"),
          "Slider limit mate is listed with its state and does not change the 1 DOF",
          str(mates))
    nested = s.run("CAD.ASSEMBLY.CREATE", parent=asm, name="Sub").created[0].identifier
    report = s.dof(asm)
    check(any(sc["assembly"] == nested for sc in report["scopes"]),
          "nested assembly appears as its own scope in the report",
          str([sc["assembly"] for sc in report["scopes"]]))
    check("limits" in report and report["limitations"], "the report states the solver limits")
    s.close()


def scenario_twenty_parts():
    print("[20-part] chain of 20 hinged links: insert / joint / solve / diagnose timings")
    s = Session("chain")
    count = 20
    parts = [bar(s.doc, "K%d" % i, 10, (10.0 * i, 0, 0), 0) for i in range(count)]
    s.doc.recompute()
    asm = s.run("CAD.ASSEMBLY.CREATE", name="Chain").created[0].identifier
    L = {}
    start = time.perf_counter()
    for part in parts:
        L[part.Name] = s.run("CAD.ASSEMBLY.INSERT", assembly=asm, source=part.Name,
                             name="L" + part.Name).created[0].identifier
        s.doc.getObject(L[part.Name]).Placement = part.Placement
    insert_ms = (time.perf_counter() - start) * 1000
    s.run("CAD.ASSEMBLY.GROUND", assembly=asm, target=L["K0"])
    start = time.perf_counter()
    for i in range(1, count):
        hinge(s, asm, "H%d" % i, L["K%d" % (i - 1)], PIN_B, L["K%d" % i], PIN_A)
    joint_ms = (time.perf_counter() - start) * 1000
    start = time.perf_counter()
    solved = s.run("CAD.ASSEMBLY.SOLVE", assembly=asm)
    solve_op_ms = (time.perf_counter() - start) * 1000
    solve_t = s.payload(solved, "solve")["timings_ms"]
    start = time.perf_counter()
    report = s.dof(asm)
    dof_op_ms = (time.perf_counter() - start) * 1000
    check(report["dof"] == count - 1 and report["classification"] == "under_constrained",
          "20-part hinge chain: %d DOF (one per hinge)" % (count - 1), str(report["dof"]))
    check(all(report["per_body"][L["K%d" % i]]["dof"] == min(i, 2) for i in range(1, count)),
          "link i has min(i, 2) instantaneous DOF: the chain is straight (a singular pose), so every hinge point is collinear")
    _numbers["twenty_part"] = {
        "parts": count, "joints": count - 1, "insert_total_ms": round(insert_ms, 1),
        "insert_per_part_ms": round(insert_ms / count, 1),
        "joint_create_total_ms": round(joint_ms, 1),
        "joint_create_per_joint_ms": round(joint_ms / (count - 1), 1),
        "native_solve_ms": solve_t["solve"], "solve_diagnose_ms": solve_t["diagnose"],
        "solve_recompute_ms": solve_t.get("recompute"), "solve_op_total_ms": round(solve_op_ms, 1),
        "dof_report_ms": report["timings_ms"], "dof_op_total_ms": round(dof_op_ms, 1)}
    print("  [numbers] " + json.dumps(_numbers["twenty_part"]))
    check(report["timings_ms"]["total"] < 5000, "DOF report of 20 parts completes in under 5 s",
          "%s ms" % report["timings_ms"]["total"])
    s.close()


def main():
    print("[q07] Q07 mechanism DOF / redundancy / conflict subset")
    for scenario in (scenario_four_bar, scenario_fixed_and_redundant, scenario_conflict,
                     scenario_types_against_native, scenario_limits_and_nesting,
                     scenario_twenty_parts):
        scenario()
    out = os.environ.get("FOAMCAD_Q07_OUT")
    if out:
        out = Path(out)
        if out.is_dir():  # run_checks passes its output folder
            out = out / "q07_numbers.json"
        out.write_text(json.dumps(_numbers, indent=2), encoding="utf-8")
    print("\n" + "=" * 72)
    if _failures:
        print("Q07 CHECK: FAILED (%d)" % len(_failures))
        for f in _failures:
            print("  - " + f)
        return 1
    print("Q07 CHECK: ALL CHECKS PASSED")
    return 0


def _run():
    try:
        return main()
    except Exception:
        import traceback
        traceback.print_exc()
        print("  [FAIL] check raised")
        return 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(_run())
