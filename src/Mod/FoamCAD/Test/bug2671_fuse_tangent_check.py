# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2671: CAD.BOOLEAN.FUSE must not report a valid result that lost an operand's volume.

FoamScan's office-chair base: a swept, tapered leg (P_leg_seed) and a caster stem cylinder
(P_caster_seed) whose side is tangent to the leg's end while the volumes overlap. The fuse
returned the stem alone (7068.58 mm3) and reported it valid. The fuse must now either keep
both volumes (vol >= max operand, <= sum) or refuse with an error; it must never return the
stem alone. Same guard for CUT / COMMON (result must not exceed the base).

Run:  FoamCADCmd Test/bug2671_fuse_tangent_check.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_counter = [0]


def check(condition: bool, description: str) -> None:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)


def q(v):
    return Quantity(float(v), "mm")


class _Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)

    def run(self, command_id, **params):
        _counter[0] += 1
        return self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=self.graph.head,
            idempotency_key=f"bug2671-{_counter[0]}", params=params))


def build_parts(env, reach=295.875402, old_frame=True):
    """The chair's leg seed and caster stem seed, from FoamScan's steps.json (06_emit)."""
    tip = reach + 6.0
    env.run("CAD.CURVE.CREATE", kind="spline", name="leg_path", closed=False,
            points=[[q(11.2), q(0), q(150)], [q(tip), q(0), q(90)]])
    env.run("CAD.SKETCH.CREATE", name="leg_s0", plane="YZ", position=[q(11.2), q(0), q(150)])
    # D47 (BUG-3609): a YZ sketch is now the stock Right plane (x world Y, normal +X); FoamScan's chair was built in
    # the old frame (x world Z, normal -X). The circle is the same, but its seam moves from world Z to world Y, and in
    # that frame the CUT's STEP file read back with intersecting wires (BUG-4006, checked below). The fixture keeps the benchmark's
    # frame, so the leg is the solid every expectation here was measured on.
    if old_frame:
        sketch = env.doc.getObject("leg_s0")
        sketch.Placement = FoamApp.Placement(sketch.Placement.Base, FoamApp.Rotation(FoamApp.Vector(0, 1, 0), -90))
        env.doc.recompute()
    env.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="leg_s0", geometry="circle",
            center=[q(0), q(0)], radius=q(19))
    r = env.run("CAD.SWEEP", name="P_leg_seed", profile="leg_s0", path="leg_path", solid=True,
                mode="binormal", binormal=[0.202154098, 0.0, 0.979353726],
                scale=[[0.0, 1.0], [1.0, 0.5263157894736842]], tolerance=q(0.05))
    print("  sweep:", r.status, r.message)
    env.run("CAD.CURVE.CREATE", kind="polyline", name="caster_prof0", closed=False,
            points=[[q(reach), q(0), q(27.5)], [q(tip), q(0), q(27.5)], [q(tip), q(0), q(90)],
                    [q(reach), q(0), q(90)], [q(reach), q(0), q(27.5)]])
    r = env.run("CAD.REVOLVE", name="P_caster_seed", profile="caster_prof0", axis="Z")
    print("  revolve:", r.status, r.message)
    caster = env.doc.getObject("P_caster_seed")
    base = caster.Base
    base.x = reach  # B_leg_reach: the revolve axis point Base.x is bound to leg_reach
    caster.Base = base
    env.doc.recompute()
    return env.doc.getObject("P_leg_seed"), caster


def main():
    import Part  # noqa: PLC0415

    print("BUG-2671 fuse tangent check")
    env = _Env("bug2671")
    leg, caster = build_parts(env)
    va, vb = leg.Shape.Volume, caster.Shape.Volume
    # The raw common of the pair is empty (the same seam defect); the stem turned 30 deg about its own axis
    # (its geometry unchanged) gives the true overlap, 959.50 mm3.
    turned = caster.Shape.copy()
    turned.rotate(FoamApp.Vector(295.875402, 0, 0), FoamApp.Vector(0, 0, 1), 30.0)
    vab = leg.Shape.common(turned).Volume
    print(f"  leg {va:.3f} mm3, caster {vb:.3f} mm3, common {vab:.3f} (raw {leg.Shape.common(caster.Shape).Volume:.3f}) mm3, "
          f"caster bbox z {caster.Shape.BoundBox.ZMin:.2f}..{caster.Shape.BoundBox.ZMax:.2f}")
    check(abs(vb - 7068.583471) < 0.01, f"caster stem rebuilt at 7068.58 mm3 (got {vb:.3f})")
    check(abs(va - 198160.864535) < 1.0, f"leg seed rebuilt at 198160.86 mm3 (got {va:.3f})")
    res = env.run("CAD.BOOLEAN.FUSE", base="P_leg_seed", tool="P_caster_seed", name="F")
    fused = env.doc.getObject("F")
    print(f"  fuse status={res.status} message={res.message[:400]!r} warnings={res.warnings}")
    if res.succeeded:
        vol = fused.Shape.Volume
        print(f"  fused: valid={fused.Shape.isValid()} solids={len(fused.Shape.Solids)} vol={vol:.3f}")
        check(vol >= max(va, vb) - 1e-6 * va and vol <= va + vb + 1e-6 * va,
              f"committed fuse keeps both volumes: {max(va, vb):.2f} <= {vol:.2f} <= {va + vb:.2f}")
        check(abs(vol - (va + vb - vab)) <= 1e-3 * (va + vb),
              f"committed fuse volume {vol:.2f} = vA+vB-vAB {va + vb - vab:.2f} (0.1%)")
        check(len(fused.Shape.Solids) == 1, f"one solid (got {len(fused.Shape.Solids)})")
        out = os.path.join(tempfile.mkdtemp(prefix="bug2671-"), "F.step")
        fused.Shape.exportStep(out)
        back = Part.Shape()
        back.read(out)
        check(back.isValid() and len(back.Solids) == 1 and abs(back.Volume - vol) <= 1e-4 * vol,
              f"STEP round-trip valid ({back.isValid()}, {len(back.Solids)} solid(s), {back.Volume:.2f} mm3)")
    else:
        check("volume was lost" in res.message, "fuse refused naming the lost volume, not committed")
    FoamApp.closeDocument(env.doc.Name)

    # The chair's Acc4 shape: five patterned legs (one solid) fused with five patterned stems (five solids)
    env = _Env("bug2671p")
    build_parts(env)
    for seed, name in (("P_leg_seed", "P_leg"), ("P_caster_seed", "P_caster")):
        r = env.run("CAD.PATTERN.CIRCULAR", base=seed, axis="Z", count=5, centre=[q(0), q(0), q(0)], name=name)
        print(f"  pattern {name}: {r.status} {r.message[:200]}")
    legs, stems = env.doc.getObject("P_leg").Shape, env.doc.getObject("P_caster").Shape
    vl, vs = legs.Volume, stems.Volume
    print(f"  legs {vl:.3f} mm3 ({len(legs.Solids)} solid), stems {vs:.3f} mm3 ({len(stems.Solids)} solids)")
    res = env.run("CAD.BOOLEAN.FUSE", base="P_leg", tool="P_caster", name="F5")
    print(f"  fuse5 status={res.status} message={res.message[:300]!r}")
    if res.succeeded:
        f5 = env.doc.getObject("F5").Shape
        want = vl + vs - 5 * vab
        print(f"  fused5: valid={f5.isValid()} solids={len(f5.Solids)} vol={f5.Volume:.3f} want {want:.3f}")
        check(abs(f5.Volume - want) <= 1e-3 * want and len(f5.Solids) == 1,
              f"patterned fuse is one solid of vL+vS-5*vAB ({f5.Volume:.2f} vs {want:.2f})")
    else:
        check("volume was lost" in res.message, "patterned fuse refused naming the lost volume")
    FoamApp.closeDocument(env.doc.Name)

    # H-1: CUT and COMMON of the same pair compute the true result (vA - vAB, vAB), valid, STEP round-trip valid
    for command, name, want in (("CAD.BOOLEAN.CUT", "C", va - vab), ("CAD.BOOLEAN.COMMON", "M", vab)):
        env = _Env("bug2671" + name)
        build_parts(env)
        res = env.run(command, base="P_leg_seed", tool="P_caster_seed", name=name)
        print(f"  {name} status={res.status} message={res.message[:300]!r} warnings={res.warnings}")
        if not res.succeeded:
            check(False, f"{command} committed (refused: {res.message[:120]})")
        else:
            shape = env.doc.getObject(name).Shape
            print(f"  {name}: valid={shape.isValid()} solids={len(shape.Solids)} vol={shape.Volume:.3f} want {want:.3f}")
            check(shape.isValid() and len(shape.Solids) == 1 and abs(shape.Volume - want) <= 1e-3 * want,
                  f"{command} is one valid solid of {want:.2f} mm3 (got {shape.Volume:.2f})")
            out = os.path.join(tempfile.mkdtemp(prefix="bug2671-"), name + ".step")
            shape.exportStep(out)
            back = Part.Shape()
            back.read(out)
            check(back.isValid() and abs(back.Volume - shape.Volume) <= 1e-4 * shape.Volume,
                  f"{command} STEP round-trip valid ({back.isValid()}, {back.Volume:.2f} mm3)")
        FoamApp.closeDocument(env.doc.Name)

    # BUG-4006: in the D47 frame (the leg's seam at world Y) the CUT left the stem's contact line on three faces;
    # valid in the session, its STEP file read back with "Intersecting wires"
    env = _Env("bug2671C47")
    build_parts(env, old_frame=False)
    res = env.run("CAD.BOOLEAN.CUT", base="P_leg_seed", tool="P_caster_seed", name="C")
    if not res.succeeded:
        check(False, f"D47-frame CUT committed (refused: {res.message[:120]})")
    else:
        shape = env.doc.getObject("C").Shape
        check(shape.isValid() and len(shape.Solids) == 1, f"D47-frame CUT is one valid solid ({shape.Volume:.2f} mm3)")
        out = os.path.join(tempfile.mkdtemp(prefix="bug4006-"), "C.step")
        shape.exportStep(out)
        back = Part.Shape()
        back.read(out)
        check(back.isValid() and abs(back.Volume - shape.Volume) <= 1e-4 * shape.Volume,
              f"D47-frame CUT STEP round-trip valid ({back.isValid()}, {back.Volume:.2f} mm3)")
    FoamApp.closeDocument(env.doc.Name)

    print(f"BUG-2671: {'PASS' if not _failures else 'FAIL ' + str(len(_failures))}")
    if _failures:
        raise SystemExit(1)


main()
