# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4528 native check (FoamCADCmd): the sketch workload gives the same model with the per-command scans cut.

The BUG-2328 sketch workload (sketch, circle, three constraints, two parameters bound to it, per block) through
WorkflowService as the headless MCP server runs it, then a design point (PARAM.REGENERATE), two pads and a cut (the
headless hide and result-naming passes: the cut takes its base's name, D4), with FOAMCAD_VERIFY_INCREMENTAL=1 so
every journal-backed shortcut is checked against a full scan as it runs. The model is checked against the values the
workload sets, and a digest of every step's result and every object's state is printed (BUG4528_DIGEST): it is the
same before and after the fix.
Run:  FoamCADCmd Test/bug4528_sketch_parity_check.py      (BLOCKS=12)
"""
import hashlib
import json
import os
import sys
from pathlib import Path

os.environ["FOAMCAD_VERIFY_INCREMENTAL"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.agent.workflow import WorkflowService  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

BLOCKS = int(os.environ.get("BLOCKS", "12"))
failures = []


def check(ok, label):
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}", flush=True)
    if not ok:
        failures.append(label)


def q(v):
    return {"$type": "quantity", "value": round(float(v), 6), "unit": "mm"}


def step(cid, params, sid):
    return {"command_id": cid, "schema_version": 1, "params": params, "step_id": sid}


def workload(n):
    out = [step("PARAM.REGISTER", {"name": "a", "dimension": "length", "unit": "mm", "value": q(10),
                                   "minimum": q(1), "maximum": q(100)}, "P_a")]
    for i in range(n):  # as bug2328_scaling_check.blocks(n, "sketch")
        sk = f"S{i}"
        out += [step("PARAM.REGISTER", {"name": f"d{i}", "dimension": "length", "unit": "mm",
                                        "value": q(10 + i * 0.01), "formula": f"(a + {i * 0.01:g} mm)"}, f"P_d{i}"),
                step("CAD.SKETCH.CREATE", {"name": sk, "plane": "XY", "position": [q(0), q(0), q(i)]}, sk),
                step("CAD.SKETCH.GEOMETRY.CREATE", {"sketch": sk, "geometry": "circle", "center": [q(0), q(0)],
                                                    "radius": q(5)}, sk + "_g0"),
                step("CAD.SKETCH.CONSTRAINT.ADD", {"sketch": sk, "constraint": "distance_x", "geometry": 0, "point": 3,
                                                   "value": q(0)}, sk + "_k1"),
                step("CAD.SKETCH.CONSTRAINT.ADD", {"sketch": sk, "constraint": "distance_y", "geometry": 0, "point": 3,
                                                   "value": q(0)}, sk + "_k2"),
                step("CAD.SKETCH.CONSTRAINT.ADD", {"sketch": sk, "constraint": "diameter", "geometry": 0,
                                                   "value": q(10), "name": "dia"}, sk + "_k3"),
                step("PARAM.BIND.SKETCH", {"parameter": f"d{i}", "object": sk, "constraint": "dia"}, f"B_d{i}"),
                step("PARAM.REGISTER", {"name": f"z{i}", "dimension": "length", "unit": "mm", "value": q(i),
                                        "formula": f"(a * 0 + {i} mm)"}, f"P_z{i}"),
                step("PARAM.BIND.PROPERTY", {"parameter": f"z{i}", "object": sk, "property": "Placement.Base.z"},
                     f"B_z{i}")]
    out += [step("PARAM.REGENERATE", {"values": {"a": q(12)}}, "R_a"),
            step("CAD.PAD", {"profile": "S0", "length": q(3), "name": "Pad", "body": False}, "Pad"),
            step("CAD.PAD", {"profile": "S1", "length": q(3), "name": "Pad001", "body": False}, "Pad001"),
            step("CAD.BOOLEAN.CUT", {"base": "Pad", "tool": "Pad001"}, "Cut")]
    return out


def r6(v):
    return round(float(v), 6)


def state(doc):
    rows = []
    for o in doc.Objects:
        row = [o.Name, o.TypeId, o.Label, bool(getattr(o, "Visibility", False))]
        placement = getattr(o, "Placement", None)
        if placement is not None:
            row.append([r6(c) for c in (*placement.Base, *placement.Rotation.Q)])
        if o.TypeId == "Sketcher::SketchObject":
            row.append([(c.Name, c.Type, r6(c.Value)) for c in o.Constraints])
        shape = getattr(o, "Shape", None)
        if shape is not None and not shape.isNull():
            row.append([r6(shape.Volume), r6(shape.Area), len(shape.Faces)])
        rows.append(row)
    return rows


doc = FoamApp.newDocument("bug4528_parity")
facade = Facade(graph=RevisionGraph(root_actor="agent"), journal=OperationJournal(), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv(), document=doc)
register_families(facade)
service = WorkflowService(facade, None)
results = []
execute = facade.execute


def recorded(command, *a, **k):
    r = execute(command, *a, **k)
    results.append([command.command_id, bool(r.succeeded), sorted(e.identifier for e in r.created),
                    sorted(e.identifier for e in r.modified), list(r.warnings)])
    return r


facade.execute = recorded
steps = workload(BLOCKS)
service.put("parity", steps, str(facade.head))
outcome = service.run("parity", str(facade.head))
check(bool(outcome.get("ok")) and len(results) == len(steps) and all(r[1] for r in results),
      f"{len(steps)} steps committed ({len(results)} ran) with every journal shortcut verified against a full scan")
for i in range(BLOCKS):
    sk = doc.getObject(f"S{i}")
    dia = next((c.Value for c in sk.Constraints if c.Name == "dia"), None) if sk else None
    if sk is None or abs(sk.Placement.Base.z - i) > 1e-9 or dia is None or abs(dia - (12 + i * 0.01)) > 1e-9:
        check(False, f"S{i}: z {getattr(getattr(sk, 'Placement', None), 'Base', None)}, dia {dia}")
        break
else:
    check(True, f"every sketch sits at its z and its diameter follows a = 12 mm ({BLOCKS} sketches)")
cut = next((r for r in results if r[0] == "CAD.BOOLEAN.CUT"), None)
pads = [doc.getObject(n) for n in ("Pad", "Pad001")]
check(cut is not None and cut[1] and all(p is not None and not p.Visibility for p in pads),
      f"the cut hides both pads it consumed (headless): {cut and cut[2]}, "
      f"visible {[getattr(p, 'Visibility', None) for p in pads]}")
labels = [getattr(doc.getObject(n), "Label", None) for n in ("Cut", "Pad")]
check(labels == ["Pad", "Pad original"], f"D4: the cut keeps its base's name and the base is the original ({labels})")
digest = hashlib.sha256(json.dumps([results, state(doc)], sort_keys=True).encode()).hexdigest()
if os.environ.get("BUG4528_DUMP"):
    with open(os.environ["BUG4528_DUMP"], "w", encoding="utf-8") as f:
        json.dump({"results": results, "state": state(doc)}, f, indent=1)
print(f"BUG4528_DIGEST {digest}", flush=True)
FoamApp.closeDocument(doc.Name)
print(f"BUG4528 {'FAIL' if failures else 'PASS'}", flush=True)
sys.exit(1 if failures else 0)
