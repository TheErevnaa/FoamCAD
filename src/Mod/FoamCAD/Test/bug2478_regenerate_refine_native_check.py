# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: PARAM.REGENERATE rebuilds a refined fuse to match a fresh fuse of the same operands (BUG-2478).

FoamScan's propeller is a hub revolve fused with a 3-blade CAD.PATTERN.CIRCULAR of a twisted pole-spline loft.
- At blade_twist 25 deg the refined fuse is valid, so CAD.BOOLEAN.FUSE keeps Refine.
- At 40 deg, refining the same fuse gives an invalid solid 134 mm3 short, so a fresh CAD.BOOLEAN.FUSE drops the
  refine (BUG-092).
- PARAM.SET + PARAM.REGENERATE from 25 to 40 used to rebuild the stored Refine=True and commit the invalid Body with
  only a warning.

The sections are FoamScan's emitted poles (bench propeller.ir.json, P4-airfoil-20261112). They are stored at twist 0
about the pivot (y 0, z 8), and each turns by `fraction * blade_twist`. Their pole coordinates are bound to formulas,
as the emitter binds them.

The sweep runs 25 -> 35 -> 40 -> 45 -> 40 -> 25 deg, so refining becomes unsound and sound again in both directions.
At each twist the PARAM.REGENERATE result must equal a fresh build of the propeller at that twist: both valid, volume
within 1e-6 relative, the same face count and the same refined state (refined = Refine on and not RefineSkipped, the
Part core patch's mark). A regenerate is never committed with an invalid Body.

BUG-2486, the Body route: the same hub and blades merged into a PartDesign Body (CAD.BODY.MERGE, a PartDesign::Boolean
with Refine on, refined by PartDesign::FeatureRefine) follow the same sweep. At each twist the merged Body is valid
with the volume of the Part fuse, and the feature carries RefineSkipped (the PartDesign core patch, build 3).
"""

from __future__ import annotations

import math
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
from foamcad.param.handlers import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
ratio = lambda v: Quantity(float(v), "ratio")  # noqa: E731
KNOTS = [0.0, 0.125, 0.1875, 0.25, 0.3125, 0.375, 0.4375, 0.5, 0.5625, 0.625, 0.6875, 0.75, 0.8125, 0.875, 1.0]
MULTS = [4] + [1] * 13 + [4]
PIVOT_Z = 8.0
START, TWISTS = 25.0, (25.0, 35.0, 40.0, 45.0, 40.0, 25.0)

HUB = [[0.0, 0.0, 0.0], [15.0, 0.0, 0.0], [15.0, 0.0, 16.0], [0.0, 0.0, 16.0], [0.0, 0.0, 0.0]]
SECTIONS = (  # (x, twist fraction, [(y, z - 8) at blade_twist 0])
    (12.0, 1.0, [(13.0, -0.0), (9.595734, 1.029784), (4.494024, 2.139076), (-1.537925, 2.806624), (-5.503292, 2.872551), (-8.757564, 2.415228), (-11.175712, 1.656934), (-12.664798, 0.794569), (-13.167601, -0.034269), (-12.664798, -0.657492), (-11.175711, -0.966499), (-8.757564, -1.016085), (-5.503293, -0.858654), (-1.537925, -0.67616), (4.494024, -0.348151), (9.595733, -0.111586), (13.0, -0.0)]),
    (23.75, 0.900532, [(12.721851, -2e-06), (9.390423, 0.978258), (4.39787, 2.029042), (-1.505019, 2.656584), (-5.385543, 2.714682), (-8.570187, 2.274892), (-10.936595, 1.553698), (-12.393821, 0.740051), (-12.885866, -0.033534), (-12.393821, -0.605905), (-10.936595, -0.878032), (-8.570187, -0.905684), (-5.385543, -0.743873), (-1.50502, -0.571702), (4.39787, -0.276437), (9.390423, -0.079708), (12.721851, -2e-06)]),
    (35.5, 0.801418, [(12.474937, -1e-06), (9.208167, 0.927892), (4.312512, 1.921278), (-1.475809, 2.509267), (-5.281017, 2.559407), (-8.40385, 2.136398), (-10.724329, 1.451412), (-12.153273, 0.685762), (-12.635768, -0.032884), (-12.153273, -0.554223), (-10.724329, -0.788863), (-8.40385, -0.793765), (-5.281017, -0.62685), (-1.475809, -0.46485), (4.312512, -0.202686), (9.208167, -0.04678), (12.474937, -1e-06)]),
    (47.25, 0.701595, [(12.165553, 1e-06), (8.979801, 0.875211), (4.20556, 1.808975), (-1.439208, 2.356503), (-5.150046, 2.398942), (-8.195432, 1.994218), (-10.458362, 1.347222), (-11.851867, 0.631008), (-12.322397, -0.03207), (-11.851867, -0.502733), (-10.458363, -0.701105), (-8.195431, -0.684885), (-5.150045, -0.514314), (-1.439208, -0.362789), (4.205561, -0.133005), (8.9798, -0.015949), (12.165553, 1e-06)]),
    (59.0, 0.6, [(11.7, 0.0), (8.63616, 0.816745), (4.044621, 1.685329), (-1.384133, 2.190123), (-4.952963, 2.225501), (-7.881807, 1.842828), (-10.05814, 1.238267), (-11.398318, 0.575091), (-11.850841, -0.030842), (-11.398318, -0.451723), (-10.05814, -0.616875), (-7.881808, -0.5836), (-4.952963, -0.412994), (-1.384133, -0.272703), (4.044621, -0.073496), (8.63616, 0.009633), (11.7, 0.0)]),
    (75.5, 0.453145, [(10.677162, 3e-06), (7.881169, 0.720976), (3.691032, 1.484892), (-1.26313, 1.924298), (-4.519965, 1.95128), (-7.192764, 1.608462), (-9.178837, 1.074001), (-10.401854, 0.493811), (-10.814816, -0.028149), (-10.401853, -0.381233), (-9.178836, -0.506938), (-7.192764, -0.459322), (-4.519964, -0.297227), (-1.263129, -0.174505), (3.691032, -0.013967), (7.881169, 0.033163), (10.677162, 3e-06)]),
    (92.0, 0.302796, [(9.346366, 1e-06), (6.898865, 0.613799), (3.230984, 1.262084), (-1.105694, 1.631621), (-3.956599, 1.651472), (-6.296262, 1.355933), (-8.034792, 0.900343), (-9.105372, 0.410237), (-9.466864, -0.024638), (-9.105372, -0.311687), (-8.034791, -0.403954), (-6.296262, -0.350018), (-3.956599, -0.203579), (-1.105693, -0.099921), (3.230984, 0.025504), (6.898864, 0.046342), (9.346366, 1e-06)]),
    (108.5, 0.151049, [(7.892387, -1e-06), (5.825635, 0.502059), (2.728352, 1.030329), (-0.933685, 1.328204), (-3.341086, 1.34143), (-5.316776, 1.096138), (-6.784849, 0.722926), (-7.688884, 0.325744), (-7.994139, -0.020803), (-7.688884, -0.242521), (-6.784849, -0.303755), (-5.316776, -0.246707), (-3.341086, -0.118778), (-0.933685, -0.034784), (2.728352, 0.056953), (5.825635, 0.055384), (7.892387, -1e-06)]),
    (125.0, 0.0, [(6.5, 0.0), (4.797867, 0.392602), (2.247012, 0.80305), (-0.768963, 1.030157), (-2.751646, 1.036504), (-4.378782, 0.839973), (-5.587856, 0.547385), (-6.332399, 0.241706), (-6.583801, -0.017134), (-6.332399, -0.173168), (-5.587856, -0.202167), (-4.378782, -0.140402), (-2.751646, -0.029555), (-0.768963, 0.035076), (2.247012, 0.092413), (4.797867, 0.066497), (6.5, 0.0)]),
)


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def poles(x, fraction, rel, twist):
    a = math.radians(fraction * twist)
    c, s = math.cos(a), math.sin(a)
    return [(x, y * c - z * s, PIVOT_Z + y * s + z * c) for y, z in rel]


class Model:
    def __init__(self, tag, twist):
        self.doc = FoamApp.newDocument(tag)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)
        register_param(self.facade)
        self.tag, self.count = tag, 0
        run = self.run
        run("PARAM.REGISTER", name="blade_twist", dimension="scalar", value=ratio(twist), minimum=ratio(0),
            maximum=ratio(60))
        run("PARAM.REGISTER", name="unit_mm", dimension="length", value=mm(1), unit="mm")
        run("CAD.CURVE.CREATE", kind="polyline", name="HubProfile", closed=False,
            points=[[mm(v) for v in p] for p in HUB])
        run("CAD.REVOLVE", profile="HubProfile", axis="Z", name="Hub")
        names = []
        for k, (x, fraction, rel) in enumerate(SECTIONS):
            name = f"Sec{k}"
            run("CAD.CURVE.CREATE", kind="spline", name=name, closed=False, degree=3, knots=KNOTS, mults=MULTS,
                poles=[[mm(v) for v in p] for p in poles(x, fraction, rel, twist)])
            names.append(name)
            if not fraction:
                continue
            for trig in ("cos", "sin"):
                run("PARAM.REGISTER", name=f"{trig[0]}{k}", dimension="scalar",
                    value=ratio(getattr(math, trig)(math.radians(fraction * twist))),
                    formula=f"{trig}(blade_twist * {fraction!r} * 0.017453292519943295)")
            for i, ((y, z), p) in enumerate(zip(rel, poles(x, fraction, rel, twist))):
                for axis, value, formula in (
                        ("y", p[1], f"(({y!r} * unit_mm) * c{k}) - (({z!r} * unit_mm) * s{k})"),
                        ("z", p[2], f"({PIVOT_Z!r} * unit_mm) + (({y!r} * unit_mm) * s{k}) + (({z!r} * unit_mm) * c{k})")):
                    run("PARAM.REGISTER", name=f"p{k}_{i}{axis}", dimension="length", value=mm(value), unit="mm",
                        formula=formula)
                    run("PARAM.BIND.PROPERTY", parameter=f"p{k}_{i}{axis}", object=name, property=f"Points[{i}].{axis}")
        self.loft = run("CAD.LOFT", sections=names, solid=True, ruled=False, check_compatibility=False, name="Blade")
        run("CAD.PATTERN.CIRCULAR", base="Blade", axis="Z", count=3, centre=[mm(0)] * 3, name="Blades")
        self.fuse = run("CAD.BOOLEAN.FUSE", base="Hub", tool="Blades", name="Body")

    def run(self, operation, **params):
        self.count += 1
        result = self.facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                             expected_revision=self.graph.head,
                                             idempotency_key=f"{self.tag}-{self.count}", params=params))
        if not result.succeeded and not operation.startswith("PARAM.SET") and operation != "PARAM.REGENERATE":
            print(f"     {self.tag} {operation}: {result.status.value} {result.message}", flush=True)
        return result

    def body(self):
        obj = self.doc.getObject("Body")
        if obj is None:
            return None, False, 0.0
        return obj, obj.Shape.isValid(), obj.Shape.Volume


def state(obj):
    """(face count, refined): refined is Refine on and not skipped by Part's execute (BUG-2478 core patch)."""
    if obj is None:
        return 0, None
    return len(obj.Shape.Faces), bool(obj.Refine) and not bool(getattr(obj, "RefineSkipped", False))


def fresh_build(twist):
    """A fresh propeller at `twist`: (valid, volume, faces, refined), and at 40 deg the fixture's own check."""
    fresh = Model(f"Bug2478Fresh{int(twist)}", twist)
    try:
        fobj, fvalid, fvolume = fresh.body()
        faces, refined = state(fobj)
        if twist == 40.0:
            # The fixture must reach the fault: refining this fuse of these operands is invalid.
            raw = fresh.doc.addObject("Part::MultiFuse", "RawRefined")
            raw.Shapes = [fresh.doc.getObject("Hub"), fresh.doc.getObject("Blades")]
            raw.Refine = True
            fresh.doc.recompute()
            skipped = bool(getattr(raw, "RefineSkipped", False))
            check(f"fixture: at 40 deg refining the fuse is unsound (raw refined valid={raw.Shape.isValid()}, "
                  f"volume {raw.Shape.Volume:.6f}, RefineSkipped={skipped}) and the fresh fuse is unrefined "
                  f"(faces {faces}, refined {refined})",
                  (skipped or not raw.Shape.isValid()) and refined is False)
        return fvalid, fvolume, faces, refined
    finally:
        FoamApp.closeDocument(fresh.doc.Name)


def body_route():
    """BUG-2486: the propeller merged in a PartDesign Body follows the sweep, valid, with the Part fuse's volume."""
    live = Model("Bug2486Body", START)
    try:
        merged = live.run("CAD.BODY.MERGE", base="Hub", tools=["Blades"], type="fuse", name="Merge")
        check(f"Body route: CAD.BODY.MERGE of Hub and Blades at {START:g} deg ({merged.status.value}: "
              f"{merged.message})", merged.succeeded)
        if not merged.succeeded:
            return
        # CAD.BODY.MERGE leaves Refine at the preference default; the case is about the refine, so it is set on.
        live.doc.getObject("Merge").Refine = True
        for twist in TWISTS:
            live.run("PARAM.SET", parameter="blade_twist", value=ratio(twist))
            regen = live.run("PARAM.REGENERATE")
            merge, fuse = live.doc.getObject("Merge"), live.doc.getObject("Body")
            mshape, fshape = merge.Shape, fuse.Shape
            rel = abs(mshape.Volume - fshape.Volume) / fshape.Volume
            check(f"Body route, blade_twist {twist:g}: regenerate {regen.status.value}; Merge valid={mshape.isValid()} "
                  f"volume {mshape.Volume:.6f} faces {len(mshape.Faces)} (Refine={merge.Refine}, RefineSkipped="
                  f"{getattr(merge, 'RefineSkipped', 'absent: needs build 3')}); Part fuse volume "
                  f"{fshape.Volume:.6f}; relative {rel:.2e}",
                  regen.succeeded and mshape.isValid() and rel <= 1e-6 and merge.Refine)
        check("Body route: the merged feature carries RefineSkipped (PartDesign::FeatureRefine output, BUG-2486)",
              hasattr(live.doc.getObject("Merge"), "RefineSkipped"))
    finally:
        FoamApp.closeDocument(live.doc.Name)


def main():
    body_route()
    live = Model("Bug2478Live", START)
    try:
        check(f"fixture: the propeller builds at {START:g} deg ({live.fuse.status.value}: {live.fuse.message})",
              live.fuse.succeeded and live.body()[1])
        fresh = {}
        for twist in TWISTS:
            head, before = live.graph.head, live.body()[2]
            set_ = live.run("PARAM.SET", parameter="blade_twist", value=ratio(twist))
            regen = live.run("PARAM.REGENERATE")
            body, valid, volume = live.body()
            faces, refined = state(body)
            if twist not in fresh:
                fresh[twist] = fresh_build(twist)
            fvalid, fvolume, ffaces, frefined = fresh[twist]
            if regen.succeeded:
                rel = abs(volume - fvolume) / fvolume if fvolume else math.inf
                check(f"blade_twist {twist:g}: recomputed valid={valid} volume {volume:.6f} faces {faces} refined "
                      f"{refined} (Refine={getattr(body, 'Refine', None)}); fresh valid={fvalid} volume {fvolume:.6f} "
                      f"faces {ffaces} refined {frefined}; relative {rel:.2e}; warnings {regen.warnings}",
                      set_.succeeded and valid and fvalid and rel <= 1e-6 and faces == ffaces
                      and refined == frefined)
            else:
                # A refused regenerate keeps the old state, but here a valid result exists, so it is a failure.
                check(f"blade_twist {twist:g}: PARAM.REGENERATE refused ({regen.message}); old state kept "
                      f"(head {live.graph.head == head}, volume {volume:.6f} = {before:.6f}); a fresh build "
                      f"is valid={fvalid}", False)
    finally:
        FoamApp.closeDocument(live.doc.Name)
    print(f"bug2478_regenerate_refine_native_check: {passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
