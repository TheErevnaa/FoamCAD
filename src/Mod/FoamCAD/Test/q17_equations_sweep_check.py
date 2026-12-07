# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q17 (plan III.7): unit-aware equations, cycle, invalid range, failed configuration, parameter sweep.

The bolt of Q03 (head + shank + chamfer, volume in closed form) driven by registered parameters:

    V = pi*r^2*L + pi*rh^2*hh - pi*c^2*(r - c/3)        (chamfer present)

Sections: unit-aware equation (total_length = length + head_h; length + 5 deg refused), cycle refused with
its members, a value outside min/max refused, a configuration that cannot rebuild refused and rolled back,
then PARAM.STUDY.RUN: a sweep with one out-of-range point and one point that does not rebuild (both recorded
failed, the later points still run, the document ends where it started, the table is repeatable and exports to
CSV / JSON), a sweep per configuration (no cross-configuration contamination), and the same table after
save and reopen.

Judged by [PASS]/[FAIL] lines.   Run:  foamcadcmd Test/q17_equations_sweep_check.py
"""


from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent import persistence as history  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.param import configs as C  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision.persistence import load_from_document, save_to_document  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
_failures: list[str] = []

#: name -> (shank d, length, head d, head h, chamfer, part number, material, suppress chamfer)
BOLTS = {
    "M6": (6.0, 20.0, 10.0, 4.0, 0.6, "BLT-M6x20", "Steel 8.8", False),
    "M7": (7.0, 25.0, 11.0, 4.8, 0.7, "BLT-M7x25", "Steel 8.8", False),
    "M8": (8.0, 30.0, 13.0, 5.3, 0.8, "BLT-M8x30", "Brass", True),
    "M9": (9.0, 35.0, 14.0, 6.0, 0.9, "BLT-M9x35", "Steel 10.9", False),
    "M10": (10.0, 40.0, 16.0, 6.4, 1.0, "BLT-M10x40", "Stainless A2", False),
}
DENSITY = {"Steel 8.8": 7.85e-3, "Brass": 8.5e-3, "Steel 10.9": 7.85e-3, "Stainless A2": 8.0e-3}  # g/mm3


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def volume(d, length, hd, hh, c, chamfered=True) -> float:
    r, rh = d / 2.0, hd / 2.0
    v = math.pi * r * r * length + math.pi * rh * rh * hh
    return v - (math.pi * c * c * (r - c / 3.0) if chamfered else 0.0)


def mm(v):
    return Quantity(float(v), "mm")


def _facade(doc, regions, graph=None, journal=None):
    facade = Facade(document=doc, graph=graph or RevisionGraph(root_actor="user"),
                    regions=regions, capabilities=CapabilityRegistry.from_csv(),
                    journal=journal if journal is not None else OperationJournal())
    register_param(facade)
    register_naming(facade)
    return facade


def _run(facade, command_id, **params):
    return facade.execute(Command(command_id, Actor.USER, Source.GUI, facade.head,
                                  uuid4().hex, params))


def build_bolt(doc):
    body = doc.addObject("PartDesign::Body", "Bolt")
    shank = body.newObject("PartDesign::AdditiveCylinder", "Shank")
    shank.Radius, shank.Height = 3.0, 20.0
    head = body.newObject("PartDesign::AdditiveCylinder", "Head")
    head.Radius, head.Height = 5.0, 4.0
    head.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 0), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), 180))
    doc.recompute()
    # The circular edge at the free end of the shank.
    edge = next(i for i, e in enumerate(head.Shape.Edges, 1)
                if e.Curve.__class__.__name__ == "Circle" and abs(e.Curve.Center.z - 20.0) < 1e-6)
    chamfer = body.newObject("PartDesign::Chamfer", "Chamfer")
    chamfer.Base = (head, [f"Edge{edge}"])
    chamfer.Size = 0.6
    doc.recompute()
    return body, shank, head, chamfer




def registry_of(regions):
    return getattr(regions, "__foamcad_parameters__")


def _rows(facade):
    return {row["export_name"]: row for row in facade.parameters()}


def main() -> int:
    print("=" * 72)
    print("FoamCAD Q17 equations / cycle / range / failed configuration / parameter sweep")
    print("=" * 72)

    doc = FoamApp.newDocument("Q17Author")
    doc.UndoMode = 1
    body, shank, head, chamfer = build_bolt(doc)
    regions = RegionTable()
    facade = _facade(doc, regions)
    d, length, hd, hh, c = BOLTS["M6"][:5]

    print("\n[1] Unit-aware equations")
    for name, value in (("Shank d", d), ("Length", length), ("Head d", hd), ("Head h", hh), ("Chamfer", c)):
        r = _run(facade, "PARAM.REGISTER", name=name, value=mm(value), minimum=mm(0.1))
        check(r.succeeded, f"{name} = {value} mm registered")
    for name, formula in (("Shank r", "shank_d / 2"), ("Head r", "head_d / 2"),
                          ("Total length", "length + head_h")):
        r = _run(facade, "PARAM.REGISTER", name=name, formula=formula)
        check(r.succeeded, f"{name} = {formula} ({r.message})")
    for pid, obj, prop in (("shank_r", "Shank", "Radius"), ("length", "Shank", "Height"),
                           ("head_r", "Head", "Radius"), ("head_h", "Head", "Height"),
                           ("chamfer", "Chamfer", "Size")):
        r = _run(facade, "PARAM.BIND.PROPERTY", parameter=pid, object=obj, property=prop)
        check(r.succeeded, f"{pid} -> {obj}.{prop}")
    r = _run(facade, "PARAM.REGENERATE", values={})
    check(abs(_rows(facade)["total_length"]["value"] - (length + hh)) < 1e-12
          and _rows(facade)["total_length"]["dimension"] == "length",
          f"total_length = length + head_h = {_rows(facade)['total_length']['value']} mm (want {length + hh})")
    r = _run(facade, "PARAM.REGISTER", name="Skew", dimension="length", formula="length + 5 deg")
    check(not r.succeeded and "angle" in r.message and "length" in r.message and "skew" not in _rows(facade),
          f"length + 5 deg refused, nothing registered: {r.message}")
    r = _run(facade, "PARAM.REGISTER", name="Span", formula="2 * length + 1 in")
    check(r.succeeded and abs(_rows(facade)["span"]["value"] - (2 * length + 25.4)) < 1e-9,
          f"2*length + 1 in = {_rows(facade).get('span', {}).get('value')} mm (want {2 * length + 25.4})")

    print("\n[2] Cycle refused, model unchanged, members named")
    _run(facade, "PARAM.REGISTER", name="A", value=mm(1.0))
    _run(facade, "PARAM.REGISTER", name="B", formula="a + 1 mm")
    snapshot = (body.Shape.Volume, doc.UndoCount, {k: v["value"] for k, v in _rows(facade).items()})
    r = _run(facade, "PARAM.REPLACE", parameter="a", formula="b + 1 mm")
    check(not r.succeeded and "a -> b -> a" in r.message,
          f"a = b + 1 mm refused with its cycle members: {r.message}")
    after = (body.Shape.Volume, doc.UndoCount, {k: v["value"] for k, v in _rows(facade).items()})
    check(_rows(facade)["a"]["formula"] == "" and after == snapshot,
          "model, parameters and undo stack unchanged")
    _run(facade, "PARAM.UNREGISTER", parameter="b")
    _run(facade, "PARAM.UNREGISTER", parameter="a")

    print("\n[3] Invalid range refused, located")
    undo_before = doc.UndoCount
    r = _run(facade, "PARAM.REGENERATE", values={"length": mm(0.05)})
    check(not r.succeeded and "minimum" in r.message and "Length" in r.message,
          f"length 0.05 mm below its minimum 0.1: {r.message}")
    check(doc.UndoCount == undo_before and abs(shank.Height.Value - length) < 1e-12, "model unchanged")

    print("\n[4] Failed configuration refused and rolled back; other configurations untouched")
    for name in ("M6", "M8"):
        bd, bl, bhd, bhh, bc, pn, mat, suppress = BOLTS[name]
        values = {"shank_d": mm(bd), "length": mm(bl), "head_d": mm(bhd), "head_h": mm(bhh), "chamfer": mm(bc)}
        params = dict(name=name, values=values, properties={"part_number": pn, "material": mat})
        if suppress:
            params["suppressed"] = ["Chamfer"]
        r = _run(facade, "PARAM.CONFIG.ADD", **params)
        check(r.succeeded, f"configuration {name} added")
    r = _run(facade, "PARAM.CONFIG.ADD", name="Bad", values={"shank_d": mm(4.0), "chamfer": mm(3.0)})
    check(r.succeeded, "Bad (4 mm shank, 3 mm chamfer) accepted at definition")
    r = _run(facade, "PARAM.CONFIG.ACTIVATE", name="M6")
    check(r.succeeded and abs(body.Shape.Volume - volume(d, length, hd, hh, c)) < 1e-6 * body.Shape.Volume,
          f"M6 active, volume {body.Shape.Volume:.4f}")
    registry = registry_of(regions)

    def frozen_configs():
        return [(x["name"], dict(x["values"]), list(x["suppressed"]), dict(x["properties"]))
                for x in registry.configurations]

    frozen = frozen_configs()

    def model():
        return (round(body.Shape.Volume, 9), shank.Radius.Value, shank.Height.Value, chamfer.Suppressed,
                registry.active_configuration, {p.export_name: p.value for p in registry.parameters.values()})

    before, undo0 = model(), list(doc.UndoNames)
    r = _run(facade, "PARAM.CONFIG.ACTIVATE", name="Bad")
    check(not r.succeeded and "Chamfer" in r.message and "'M6' remains active" in r.message,
          f"activating Bad refused naming the feature: {r.message}")
    check(model() == before and list(doc.UndoNames) == undo0,
          "model, parameters, active configuration and undo stack unchanged")
    check(frozen_configs() == frozen, "no configuration was changed")

    print("\n[5] Parameter sweep: one out-of-range point, one point that does not rebuild")
    out = Path(tempfile.mkdtemp(prefix="foamcad_q17_"))
    points = [{"length": mm(20.0)},
              {"length": mm(0.05)},                            # below the declared minimum
              {"shank_d": mm(4.0), "chamfer": mm(3.0)},        # chamfer larger than the shank: no rebuild
              {"length": Quantity(1.0, "in")},                 # unit-aware: 25.4 mm
              {"length": mm(40.0)}]
    before, undo0 = model(), doc.UndoCount
    r = _run(facade, "PARAM.STUDY.RUN", points=points, export_path=str(out / "sweep.csv"))
    check(r.succeeded, f"study ran ({r.status.value}: {r.message})")
    table = next((a.payload for a in r.artifacts if a.kind == "parameter_study"), None)
    rows = table["rows"] if table else []
    check([x["status"] for x in rows] == ["ok", "failed", "failed", "ok", "ok"],
          f"statuses {[x['status'] for x in rows]}")
    if len(rows) == 5:
        check("minimum" in rows[1]["reason"] and "Length" in rows[1]["reason"], f"point 2: {rows[1]['reason']}")
        check("Chamfer" in rows[2]["reason"], f"point 3 names the failing feature: {rows[2]['reason']}")
        for i, ln in ((0, 20.0), (3, 25.4), (4, 40.0)):
            want = volume(d, ln, hd, hh, c)
            got = rows[i]["outputs"]["volume_mm3"]
            check(abs(got - want) < 1e-6 * want,
                  f"point {i + 1}: length {ln} volume {got:.6f} = closed form {want:.6f}")
            check(abs(rows[i]["resolved"]["total_length"] - (ln + hh)) < 1e-9,
                  f"point {i + 1}: total_length {rows[i]['resolved']['total_length']} = {ln + hh}")
    check(model() == before, "document, parameters and active configuration end exactly as they started")
    check(doc.UndoCount - undo0 <= 1, f"at most one undo step for the whole run ({doc.UndoCount - undo0})")
    check(all("Invalid" not in o.State and "Error" not in o.State for o in doc.Objects),
          "no object left in an error state")
    again = _run(facade, "PARAM.STUDY.RUN", points=points)
    table2 = next((a.payload for a in again.artifacts if a.kind == "parameter_study"), {})
    check(table and table2.get("rows") == rows and table2.get("digest") == table["digest"],
          f"repeat run gives the identical table (digest {table['digest'] if table else '-'})")
    _run(facade, "PARAM.STUDY.RUN", points=points, export_path=str(out / "sweep.json"))
    import csv as _csv
    import json as _json
    with open(out / "sweep.csv", encoding="utf-8") as handle:
        csv_rows = list(_csv.DictReader(handle))
    check([x["status"] for x in csv_rows] == ["ok", "failed", "failed", "ok", "ok"]
          and "minimum" in csv_rows[1]["reason"], "CSV carries every row, failed ones with their reason")
    with open(out / "sweep.json", encoding="utf-8") as handle:
        summary = _json.load(handle)["summary"]
    check(summary == {"points": 5, "ok": 3, "failed": 2, "cancelled": 0},
          f"JSON carries the summary {summary}")

    print("\n[6] Sweep per configuration: no cross-configuration contamination")
    before = model()
    r = _run(facade, "PARAM.STUDY.RUN", grid={"length": [mm(20.0), mm(40.0)]}, configurations=["M6", "M8", "Bad"])
    t = next((a.payload for a in r.artifacts if a.kind == "parameter_study"), {"rows": []})
    got = [(x["configuration"], x["status"]) for x in t["rows"]]
    check(got == [("M6", "ok"), ("M6", "ok"), ("M8", "ok"), ("M8", "ok"), ("Bad", "failed"), ("Bad", "failed")],
          f"statuses per configuration {got}")
    if len(t["rows"]) == 6:
        for x, (cfg, ln) in zip(t["rows"][:4], (("M6", 20.0), ("M6", 40.0), ("M8", 20.0), ("M8", 40.0))):
            bd, _l, bhd, bhh, bc, _pn, _mat, supp = BOLTS[cfg]
            want = volume(bd, ln, bhd, bhh, bc, chamfered=not supp)
            check(abs(x["outputs"]["volume_mm3"] - want) < 1e-6 * want,
                  f"{cfg} length {ln}: volume {x['outputs']['volume_mm3']:.6f} = closed form {want:.6f}")
        check("Chamfer" in t["rows"][4]["reason"], f"Bad is failed with the feature named: {t['rows'][4]['reason']}")
    check(model() == before and not chamfer.Suppressed,
          "model, parameters, active configuration and chamfer suppression as they were (M8 did not leak)")
    check(frozen_configs() == frozen, "no configuration changed")

    print("\n[7] Save and reopen: the same sweep gives the same table")
    save_to_document(doc, regions)
    history.save_to_document(facade)
    path = str(out / "q17.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc2 = FoamApp.openDocument(path)
    doc2.UndoMode = 1
    graph, journal = history.load_from_document(doc2)
    regions2 = load_from_document(doc2)
    regions2.bind_document(doc2.Name)
    facade2 = _facade(doc2, regions2, graph, journal)
    r = _run(facade2, "PARAM.STUDY.RUN", points=points)
    t2 = next((a.payload for a in r.artifacts if a.kind == "parameter_study"), None)
    check(t2 is not None and t2["rows"] == rows,
          f"reopened document gives the identical table ({t2['digest'] if t2 else r.message})")
    FoamApp.closeDocument(doc2.Name)

    print("\n" + "=" * 72)
    print("SUMMARY: %d check(s) failed" % len(_failures))
    print("RESULT: " + ("PASS" if not _failures else f"FAIL ({len(_failures)}): {_failures}"))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
