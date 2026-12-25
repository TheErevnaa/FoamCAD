# SPDX-License-Identifier: LGPL-2.1-or-later
"""Rotating and porous regions reach FoamMesh, a second zone needs no names from the user, the midsurface counts right.

- F-11-14: after CFD.ROTATING_REGION or CFD.POROUS_REGION the FoamMesh section holds both sides of the zone boundary in
  the BREP, STEP and STL files. The two bodies share those faces; each side has face numbers of its own.
- F-11-15: a second zone made with the default names is committed under free names.
- F-11-13: the skin that CFD.MIDSURFACE did not cover, when one face pairs with two.
Run: Distribution/run_checks.py --filter p38_zone_handover_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, finish, handoff, is_main, mm, name_rest, watchdog  # noqa: E402

import Part  # noqa: E402


def model_with(kind):
    model = Model("Zone")
    model.feature("Air", Part.makeBox(200, 100, 100))
    model.must("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["Air"])
    model.must("SEM.SURFACE.CREATE", name="wall", role="wall", remainder_of=["Air"])
    if kind:
        zone(model, kind, "Air", 45)
    return model


def zone(model, kind, fluid, x, **more):
    return model.run("CFD.%s_REGION" % kind, fluid=fluid, radius=mm(20), height=mm(30), base=[mm(x), mm(50), mm(50)],
                     axis=[1, 0, 0], **more)


def shown(model):
    """The visible bodies, the largest last."""
    return sorted((o for o in model.doc.Objects if getattr(o, "Shape", None) and o.Shape.Solids and o.Visibility),
                  key=lambda o: o.Shape.Volume)


def handed_over():
    """F-11-14 zones in the FoamMesh section"""
    for kind in ("", "ROTATING", "POROUS"):
        label = "F-11-14 %s region" % kind.lower() if kind else "control: no zone"
        model = model_with(kind)
        if kind == "POROUS":  # it makes no pair of its own, so its faces are named as the refusal asks for
            inner, outer = shown(model)
            faces = model.faces(outer.Name, lambda c, f: 40 < c.x < 80 and abs(c.y - 50) < 21 and abs(c.z - 50) < 21)
            model.must("SEM.SURFACE.CREATE", name="zone_out", role="interface_side", members=faces)
            name_rest(model, inner.Name, "zone_in")
        result, data = handoff(model)
        findings = [(f["code"], f["message"][:90]) for f in data.get("validation", {}).get("findings", ()) if f["severity"] == "blocking"]
        check(label + ": nothing blocks the section", result.succeeded and not findings, findings or str(result.message)[:200])
        surfaces = data.get("surfaces", [])
        numbers = [row["index"] for s in surfaces for row in (s.get("brep") or (s.get("in") or {}).get("brep") or {}).get("faces", ())]
        faces = sum(len(o.Shape.Faces) for o in shown(model))
        check(label + ": every face of every body has a number of its own in the BREP",
              len(numbers) == len(set(numbers)) == faces, "%d numbers, %d different, %d faces" % (len(numbers), len(set(numbers)), faces))
        model.close()


def second_zone():
    """F-11-15 a second zone"""
    for kind in ("ROTATING", "POROUS"):
        for label, more in (("control: %s, own names" % kind.lower(), {"name": "Second", "region_name": "Second zone"}),
                            ("F-11-15 %s, default names" % kind.lower(), {})):
            model = model_with(kind)
            result = zone(model, kind, shown(model)[-1].Name, 115, **more)
            names = [r.export_name for r in model.table.regions.values()]
            check(label, "already used" not in str(result.message) and "is used by" not in str(result.message)
                  and len(names) == len(set(names)) and len(shown(model)) == 3, (result.status.value, str(result.message)[:200]))
            model.close()


def midsurface():
    """F-11-13 the skin that the midsurface does not cover"""
    plate = Part.makeBox(100, 60, 2)
    for label, shape, patches in (
            ("control: a plate", plate, 1),
            ("F-11-13 a T section", plate.fuse(Part.makeBox(2, 60, 40, V(49, 0, 0))).removeSplitter(), 3)):
        model = Model("Mid")
        model.feature("B", shape)
        data = next(a.payload for a in model.must("CFD.MIDSURFACE", object="B").artifacts if a.kind == "midsurface")
        # the skin of the flat walls without their thin edges, less twice what the patches cover
        edges = sum(f.Area for f in shape.Faces if min(f.BoundBox.XLength, f.BoundBox.YLength, f.BoundBox.ZLength) < 1e-6
                    and sorted((f.BoundBox.XLength, f.BoundBox.YLength, f.BoundBox.ZLength))[1] < 2.001)
        right = shape.Area - edges - 2 * sum(p["area_mm2"] for p in data["pairs"])
        check(label, abs(data["uncovered_area_mm2"] - max(right, 0)) < max(0.02 * shape.Area, 1),
              "it says %.0f mm2, right is about %.0f" % (data["uncovered_area_mm2"], right))
        model.close()


if is_main(__name__):
    watchdog(170)
    raise SystemExit(finish(handed_over, second_zone, midsurface))
