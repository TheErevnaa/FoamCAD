# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q03 subset / Q17 failed configuration (plan III.7): a bolt with five configurations.

A PartDesign Body (head cylinder + shank cylinder + a chamfer on the shank end)
driven by registered parameters. Five configurations M6..M10 hold diameter,
length, head size, chamfer size, part number and material; M8 suppresses the
chamfer. The check switches through all of them and compares the body volume and
the mass (volume x material density) with the closed form, shows no configuration
changes another, refuses a configuration whose chamfer cannot be built (the
previous configuration stays intact), and saves / reopens.

    V = pi*r^2*L + pi*rh^2*hh - pi*c^2*(r - c/3)        (chamfer present)

Judged by [PASS]/[FAIL] lines.   Run:  foamcadcmd Test/q03_config_check.py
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


def main() -> int:
    print("=" * 72)
    print("FoamCAD Q03 bolt configurations (CR-06 / PM-5)")
    print("=" * 72)

    doc = FoamApp.newDocument("BoltAuthor")
    doc.UndoMode = 1
    body, shank, head, chamfer = build_bolt(doc)
    regions = RegionTable()
    facade = _facade(doc, regions)

    d, length, hd, hh, c = BOLTS["M6"][:5]
    print("\n[1] Parameters bound to the bolt features")
    for name, value in (("Shank d", d), ("Length", length), ("Head d", hd), ("Head h", hh), ("Chamfer", c)):
        r = _run(facade, "PARAM.REGISTER", name=name, value=mm(value), minimum=mm(0.1))
        check(r.succeeded, f"{name} = {value} mm registered ({r.status.value})")
    for name, formula in (("Shank r", "shank_d / 2"), ("Head r", "head_d / 2")):
        r = _run(facade, "PARAM.REGISTER", name=name, formula=formula)
        check(r.succeeded, f"{name} = {formula}")
    for pid, obj, prop in (("shank_r", "Shank", "Radius"), ("length", "Shank", "Height"),
                           ("head_r", "Head", "Radius"), ("head_h", "Head", "Height"),
                           ("chamfer", "Chamfer", "Size")):
        r = _run(facade, "PARAM.BIND.PROPERTY", parameter=pid, object=obj, property=prop)
        check(r.succeeded, f"{pid} -> {obj}.{prop}")
    r = _run(facade, "PARAM.REGENERATE", values={})
    check(abs(body.Shape.Volume - volume(d, length, hd, hh, c)) < 1e-6 * body.Shape.Volume,
          f"M6 model volume {body.Shape.Volume:.4f} = closed form {volume(d, length, hd, hh, c):.4f}")

    print("\n[2] Five configurations (the first is the model as it stands)")
    for name, (d, length, hd, hh, c, pn, mat, suppress) in BOLTS.items():
        values = {"shank_d": mm(d), "length": mm(length), "head_d": mm(hd), "head_h": mm(hh), "chamfer": mm(c)}
        params = dict(name=name, values=values, properties={"part_number": pn, "material": mat,
                                                            "description": f"Hex bolt {name} x {length:g}"})
        if suppress:
            params["suppressed"] = ["Chamfer"]
        r = _run(facade, "PARAM.CONFIG.ADD", **params)
        check(r.succeeded, f"configuration {name} added ({r.status.value}: {r.message})")
    registry = getattr(regions, "__foamcad_parameters__")
    check(C.names(registry) == list(BOLTS), f"configurations in order: {C.names(registry)}")
    check(registry.active_configuration == "", "none is active yet: the values given differ from the model")

    def model_state():
        return (round(body.Shape.Volume, 6), shank.Radius.Value, shank.Height.Value, chamfer.Suppressed)

    def expect(name):
        d, length, hd, hh, c, pn, mat, suppress = BOLTS[name]
        want = volume(d, length, hd, hh, c, chamfered=not suppress)
        return want, want * DENSITY[mat]

    def switch(name, prove_undo=True):
        nonlocal registry
        was = model_state()
        r = _run(facade, "PARAM.CONFIG.ACTIVATE", name=name)
        ok = check(r.succeeded, f"activate {name} ({r.status.value}: {r.message})")
        now = model_state()
        want, mass = expect(name)
        vol = body.Shape.Volume
        check(abs(vol - want) < 1e-6 * want, f"{name}: volume {vol:.4f} = closed form {want:.4f}")
        check(abs(vol * DENSITY[BOLTS[name][6]] - mass) < 1e-6 * mass,
              f"{name}: mass {vol * DENSITY[BOLTS[name][6]]:.4f} g = {mass:.4f} g ({BOLTS[name][6]})")
        check(chamfer.Suppressed == BOLTS[name][7], f"{name}: chamfer suppressed = {chamfer.Suppressed}")
        check(registry.active_configuration == name, f"{name}: is the active configuration")
        if prove_undo and ok and was != now:
            # One Undo returns the previous model, one Redo brings this one back.
            doc.undo()
            check(model_state() == was, f"{name}: one Undo restores the previous model")
            doc.redo()
            check(model_state() == now, f"{name}: one Redo returns it")
            facade.sync_semantics_from_document()
            registry = registry_of(regions)
            check(registry.active_configuration == name, f"{name}: active after undo/redo")
        return ok

    print("\n[3] Switch through all five, forward then backward")
    frozen = {r["name"]: (dict(r["values"]), list(r["suppressed"]), dict(r["properties"]))
              for r in C.rows(regions)}
    for name in list(BOLTS) + list(reversed(list(BOLTS))):
        switch(name)

    print("\n[4] Isolation: no switch changed any configuration; properties per configuration")
    now = {r["name"]: (dict(r["values"]), list(r["suppressed"]), dict(r["properties"]))
           for r in C.rows(regions)}
    check(now == frozen, "values, suppression and properties of all five are byte-for-byte unchanged")
    for name, (_d, _l, _hd, _hh, _c, pn, mat, _s) in BOLTS.items():
        props = next(r for r in C.rows(regions) if r["name"] == name)["properties"]
        check(props["part_number"] == pn and props["material"] == mat,
              f"{name}: part number {props['part_number']}, material {props['material']}")

    print("\n[5] Deterministic suppression: M8 suppresses the chamfer, its neighbours do not")
    switch("M7")
    v7 = body.Shape.Volume
    switch("M8")
    check(chamfer.Suppressed and abs(body.Shape.Volume - volume(8, 30, 13, 5.3, 0.8, False)) < 1e-6 * v7,
          "M8: chamfer suppressed, volume has no chamfer")
    switch("M9")
    check(not chamfer.Suppressed, "M9: chamfer back")
    again = []
    for _ in range(3):
        switch("M8")
        again.append(model_state())
        switch("M9")
    check(len(set(again)) == 1, f"M8 gives the same model every time ({len(set(again))} distinct state)")

    print("\n[6] A configuration that cannot rebuild is refused; the previous one is intact")
    r = _run(facade, "PARAM.CONFIG.ADD", name="Bad", values={"shank_d": mm(4.0), "chamfer": mm(3.0)},
             properties={"part_number": "BLT-BAD"})
    check(r.succeeded, f"Bad (4 mm shank, 3 mm chamfer) is accepted at definition ({r.message})")
    before = (model_state(), registry.active_configuration,
              {p.export_name: p.value for p in registry.parameters.values()},
              {r_["name"]: dict(r_["values"]) for r_ in C.rows(regions)})
    undo0 = list(doc.UndoNames)
    r = _run(facade, "PARAM.CONFIG.ACTIVATE", name="Bad")
    check(not r.succeeded, f"activating Bad is refused ({r.status.value})")
    check("Chamfer" in r.message, f"the failing feature is named: {r.message}")
    check("'M9' remains active" in r.message, "the message says M9 stays active")
    after = (model_state(), registry.active_configuration,
             {p.export_name: p.value for p in registry.parameters.values()},
             {r_["name"]: dict(r_["values"]) for r_ in C.rows(regions)})
    check(after == before, "model, active configuration, parameter values and all configurations unchanged")
    check(list(doc.UndoNames) == undo0, "no undo step was added by the refusal")
    check(all("Invalid" not in o.State and "Error" not in o.State for o in doc.Objects),
          "no object is left in an error state")
    check(abs(body.Shape.Volume - volume(9, 35, 14, 6.0, 0.9)) < 1e-6 * body.Shape.Volume,
          "M9 volume is still the closed form")
    r = _run(facade, "PARAM.CONFIG.UPDATE", name="Bad", suppressed=["Chamfer"])
    check(r.succeeded, "Bad can be repaired by suppressing the chamfer")
    r = _run(facade, "PARAM.CONFIG.ACTIVATE", name="Bad")
    check(r.succeeded and abs(body.Shape.Volume - volume(4, 35, 14, 6.0, 3.0, False)) < 1e-6 * body.Shape.Volume,
          f"Bad with the chamfer suppressed rebuilds ({body.Shape.Volume:.4f})")
    switch("M9")

    print("\n[7] An edit belongs to the active configuration only")
    r = _run(facade, "PARAM.REGENERATE", values={"length": mm(36.0)})
    check(r.succeeded, "length 36 mm while M9 is active")
    rows = {x["name"]: x for x in C.rows(regions)}
    check(rows["M9"]["values"]["length"] == 36.0 and rows["M10"]["values"]["length"] == 40.0
          and rows["M8"]["values"]["length"] == 30.0, "only M9 took the new length")
    switch_len = _run(facade, "PARAM.CONFIG.ACTIVATE", name="M10")
    check(switch_len.succeeded and abs(shank.Height.Value - 40.0) < 1e-9, "M10 still has length 40")
    r = _run(facade, "PARAM.CONFIG.ACTIVATE", name="M9")
    check(r.succeeded and abs(shank.Height.Value - 36.0) < 1e-9, "back on M9: length 36 kept")
    BOLTS["M9"] = (9.0, 36.0, 14.0, 6.0, 0.9, "BLT-M9x35", "Steel 10.9", False)

    print("\n[8] One Undo reverts a switch")
    switch("M7", prove_undo=False)
    doc.undo()
    facade.sync_semantics_from_document()
    registry = registry_of(regions)
    check(registry_of(regions).active_configuration == "M9" and abs(shank.Height.Value - 36.0) < 1e-9,
          f"undo: active {registry_of(regions).active_configuration}, length {shank.Height.Value}")

    print("\n[9] Save and reopen keeps every configuration")
    switch("M10", prove_undo=False)
    save_to_document(doc, regions)
    history.save_to_document(facade)
    path = str(Path(tempfile.mkdtemp(prefix="foamcad_q03_")) / "bolt.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc2 = FoamApp.openDocument(path)
    doc2.UndoMode = 1
    graph, journal = history.load_from_document(doc2)
    regions2 = load_from_document(doc2)
    regions2.bind_document(doc2.Name)
    facade2 = _facade(doc2, regions2, graph, journal)
    reg2 = getattr(regions2, "__foamcad_parameters__")
    check(C.names(reg2) == list(BOLTS) + ["Bad"], f"configurations after reopen: {C.names(reg2)}")
    check(reg2.active_configuration == "M10", f"active after reopen: {reg2.active_configuration}")
    body2, shank2, chamfer2 = doc2.getObject("Bolt"), doc2.getObject("Shank"), doc2.getObject("Chamfer")
    for name in list(BOLTS):
        r = _run(facade2, "PARAM.CONFIG.ACTIVATE", name=name)
        d, length, hd, hh, c, pn, mat, suppress = BOLTS[name]
        want = volume(d, length, hd, hh, c, chamfered=not suppress)
        check(r.succeeded and abs(body2.Shape.Volume - want) < 1e-6 * want,
              f"reopened {name}: volume {body2.Shape.Volume:.4f} = {want:.4f}")
        row = next(x for x in C.rows(regions2) if x["name"] == name)
        check(row["properties"]["part_number"] == pn and row["properties"]["material"] == mat
              and chamfer2.Suppressed == suppress, f"reopened {name}: part number, material, suppression")
    r = _run(facade2, "PARAM.CONFIG.ACTIVATE", name="Bad")
    check(r.succeeded, "Bad (chamfer suppressed) survived the reopen")
    FoamApp.closeDocument(doc2.Name)

    print("\n" + "=" * 72)
    print("RESULT: " + ("PASS" if not _failures else f"FAIL ({len(_failures)}): {_failures}"))
    return 1 if _failures else 0


def registry_of(regions):
    return getattr(regions, "__foamcad_parameters__")


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
