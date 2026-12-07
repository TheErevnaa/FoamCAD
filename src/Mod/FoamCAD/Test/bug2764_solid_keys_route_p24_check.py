# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-B, BUG-2764: the payloads the Solid-feature panels now build are accepted by the facade.

The panel builders (Gui.fillet_stations.edge_round_request, Gui.surface_keys_params.params) are pure and unit
tested; this check sends what they build through the facade on a fresh document and asserts the model changed:
  - Round Edge: plain, chordal width, conic, radius rows, propagate off, rolling ball, a name, chamfer;
  - Loft: a name and Align section wires off (check_compatibility=False) on a plain loft;
  - Sweep: a helix sweep about a Z axis through Helix axis origin.

Run (FoamCADCmd does not fire __main__ by itself): python Distribution/run_checks.py --filter bug2764
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from Gui import fillet_stations as fs  # noqa: E402
from Gui import surface_keys_params as kp  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    line = "[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else "")
    print(line.encode("ascii", "backslashreplace").decode("ascii"), flush=True)
    return bool(condition)


doc = FoamApp.newDocument("Bug2764" + uuid4().hex[:6])
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv())
register_families(facade)


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def new_solids(before):
    """Objects added since *before* (a set of names) that carry a solid."""
    return [o for o in doc.Objects if o.Name not in before and not getattr(o, "Shape", Part.Shape()).isNull()
            and o.Shape.Solids]


def mm(value):
    return Quantity(value, "mm")


ROUND = {"mode": "Round", "distance": mm(2.0), "radius_mode": "Constant", "width": mm(3.0),
         "distance1": mm(1.5), "distance2": mm(3.0), "rho": 0.5, "hold_line": "", "setback": 0.0,
         "radius_rows": "", "keep_features": (), "propagate": True, "method": "Edge", "name": ""}
CASES = (("plain round", {}), ("chordal width", {"radius_mode": "Chordal width"}),
         ("conic", {"radius_mode": "Conic"}), ("radius rows", {"radius_rows": "1:3"}),
         ("propagate off", {"propagate": False}), ("rolling ball", {"method": "Rolling ball"}),
         ("named round", {"name": "RoundNamed"}), ("chamfer", {"mode": "Chamfer", "name": "ChamferNamed"}))

try:
    for k, (label, change) in enumerate(CASES):
        box = doc.addObject("Part::Box", "RBox%d" % k)
        box.Length = box.Width = box.Height = 20
        doc.recompute()
        volume = box.Shape.Volume
        before = {o.Name for o in doc.Objects}
        op, params = fs.edge_round_request(dict(ROUND, **change), box.Name, [1, 2])
        result = run(op, **params)
        if change.get("method") == "Rolling ball":
            # a box has only convex edges: the operation refuses them by name of the method, so the key reached it
            check("Round Edge %s: method reaches the operation (refused on convex box edges)" % label,
                  not result.succeeded and "rolling-ball" in (result.message or ""), (result.message or "")[:200])
            continue
        tips = new_solids(before)
        after = tips[-1].Shape.Volume if tips else volume
        check("Round Edge %s: %s accepted and removes material" % (label, op),
              result.succeeded and after < volume - 1e-6,
              "%s %s -> %s; %s" % (sorted(params), round(volume, 3), round(after, 3), (result.message or "")[:160]))
        if change.get("name"):
            check("Round Edge %s: the typed name is the new object's name" % label,
                  doc.getObject(change["name"]) is not None, [o.Name for o in tips])

    for z, name in ((0, "LoftLow"), (20, "LoftHigh")):
        wire = Part.makePolygon([FoamApp.Vector(0, 0, z), FoamApp.Vector(10, 0, z), FoamApp.Vector(10, 10, z),
                                 FoamApp.Vector(0, 10, z), FoamApp.Vector(0, 0, z)])
        doc.addObject("Part::Feature", name).Shape = wire
    doc.recompute()
    extra = kp.params("CAD.LOFT", {"name": "LoftNamed", "check_compatibility": False})
    result = run("CAD.LOFT", sections=["LoftLow", "LoftHigh"], solid=True, **extra)
    loft = doc.getObject("LoftNamed")
    check("Loft: name and check_compatibility=False accepted on a plain loft",
          result.succeeded and loft is not None and abs(loft.Shape.Volume - 2000.0) < 1e-3,
          "%s %s" % (extra, (result.message or "")[:200]))
    check("Loft: check_compatibility=False reaches Part::Loft",
          loft is not None and getattr(loft, "CheckCompatibility", None) is False,
          getattr(loft, "CheckCompatibility", None))

    circle = Part.Wire(Part.makeCircle(1.0, FoamApp.Vector(15, 0, 0), FoamApp.Vector(0, 1, 0)))
    doc.addObject("Part::Feature", "HelixProfile").Shape = circle
    doc.recompute()
    extra = kp.params("CAD.SWEEP", {"name": "HelixNamed", "helix_origin": "10, 0, 0"})
    result = run("CAD.SWEEP", profile="HelixProfile", helix_pitch=mm(5.0), helix_turns=2.0, helix_axis="Z",
                 solid=True, **extra)
    helix = doc.getObject("HelixNamed")
    centre = helix.Shape.Solids[0].CenterOfMass if helix is not None and helix.Shape.Solids else None
    # two whole turns about the axis through x=10: the coil's centre of mass is on that axis (x=10, y=0);
    # without helix_origin the axis is the global Z through the origin (x=0)
    check("Sweep: helix_origin moves the helix axis (coil centred on x=10)",
          result.succeeded and centre is not None and abs(centre.x - 10.0) < 0.3 and abs(centre.y) < 0.3,
          "%s %s; %s" % (extra, None if centre is None else (round(centre.x, 3), round(centre.y, 3)),
                         (result.message or "")[:200]))
except Exception as exc:  # noqa: BLE001 - a crash is a failure, reported as one
    import traceback
    traceback.print_exc()
    check("fixture completes", False, repr(exc)[:300])
finally:
    FoamApp.closeDocument(doc.Name)

print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
if failed:
    raise SystemExit(1)
