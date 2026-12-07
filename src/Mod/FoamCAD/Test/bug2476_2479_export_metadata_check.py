# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2476 / 2477 / 2479 native check (FoamCADCmd), from the FoamScan P4 part-body run.

[1] BUG-2476: what CAD.PART.PROPERTIES.SET (description, custom) and CAD.OBJECT.RENAME (comment) write is
    read back by document_inspect and QUERY.DOCUMENT_INVENTORY, per object.
[2] BUG-2477: after CAD.GROUP.ASSIGN of two overlapping solids, the default geometry_export_step lists the
    members, not the group (its Shape is their compound), and the round trip passes.
[3] BUG-2479: geometry_export_step(objects=[...]) exports a named solid that a Boolean uses as an operand;
    the default export still leaves operands out.
Run:  FoamCADCmd Test/bug2476_2479_export_metadata_check.py
"""
import json
import tempfile
from pathlib import Path

import FoamApp
import Part
from _bugfix_env import Env, check, finish  # noqa: E402,I001

from foamcad.agent import handoff, inspection  # noqa: E402
from foamcad.query.read_models import ReadModels  # noqa: E402


def bodies(out: Path, name: str) -> list:
    return [b["id"] for b in json.loads((out / (name + ".json")).read_text("utf-8"))["bodies"]]


def main():
    V = FoamApp.Vector
    env = Env("bug2476")
    a = env.doc.addObject("Part::Feature", "B_foot")
    a.Shape = Part.makeBox(20, 20, 10)
    b = env.doc.addObject("Part::Feature", "B_leg")
    b.Shape = Part.makeBox(10, 10, 40, V(5, 5, 5))  # overlaps B_foot
    env.doc.recompute()

    print("[1] BUG-2476: metadata written through the facade is read back")
    r1 = env.run("CAD.PART.PROPERTIES.SET", objects=["B_foot"], description="foot plate",
                 custom={"supplier": "ACME", "finish": "anodised"})
    r2 = env.run("CAD.OBJECT.RENAME", object="B_leg", comment="vertical leg")
    check(r1.succeeded and r2.succeeded, "CAD.PART.PROPERTIES.SET and CAD.OBJECT.RENAME succeed")
    inspected = {o["id"]: o for o in inspection.inspect_document(env.doc, env.facade)["objects"]}
    foot = inspected["B_foot"].get("metadata", {})
    check(foot.get("description") == "foot plate" and foot.get("custom") == {"supplier": "ACME", "finish": "anodised"},
          f"document_inspect gives B_foot's description and custom properties ({foot})")
    leg = inspected["B_leg"].get("metadata", {})
    check(leg.get("comment") == "vertical leg", f"document_inspect gives B_leg's comment ({leg})")
    models = ReadModels(document=env.doc, graph=env.graph, regions=env.regions)
    rows = {r["name"]: r for r in models.document_inventory()["objects"]}
    check(rows.get("B_foot", {}).get("metadata", {}).get("custom", {}).get("supplier") == "ACME"
          and rows.get("B_leg", {}).get("metadata", {}).get("comment") == "vertical leg",
          f"QUERY.DOCUMENT_INVENTORY gives them too ({ {k: v.get('metadata') for k, v in rows.items()} })")

    print("[2] BUG-2477: a group is a container in the default export")
    r3 = env.run("CAD.GROUP.ASSIGN", group="bracket", objects=["B_foot", "B_leg"])
    check(r3.succeeded, "CAD.GROUP.ASSIGN succeeds")
    out = Path(tempfile.mkdtemp(prefix="foamcad_bug2477_"))
    try:
        handoff.export_document_step(env.doc, str(out), "r1")
        listed = bodies(out, "model.step")
        check(sorted(listed) == ["B_foot", "B_leg"], f"the bodies are the members only ({listed})")
        pairs = handoff._overlapping([a, b])
        check(pairs == ["B_foot/B_leg"], f"a failed round trip would name the overlapping solids ({pairs})")
    except Exception as exc:  # noqa: BLE001
        check(False, f"default export raised {type(exc).__name__}: {exc}")

    print("[3] BUG-2479: a named Boolean operand is exported")
    c = env.doc.addObject("Part::Feature", "P_arm")
    c.Shape = Part.makeBox(30, 6, 6, V(0, 40, 0))
    d = env.doc.addObject("Part::Feature", "P_hub")
    d.Shape = Part.makeCylinder(8, 6, V(0, 43, 0))
    env.doc.recompute()
    fused = env.doc.addObject("Part::MultiFuse", "Body")
    fused.Shapes = [c, d]
    env.doc.recompute()
    out2 = Path(tempfile.mkdtemp(prefix="foamcad_bug2479_"))
    try:
        handoff.export_document_step(env.doc, str(out2), "r1", ["P_arm"], "arm.step")
        listed = bodies(out2, "arm.step")
        check(listed == ["P_arm"], f"objects=['P_arm'] exports the operand ({listed})")
    except Exception as exc:  # noqa: BLE001
        check(False, f"named export raised {type(exc).__name__}: {exc}")
    out3 = Path(tempfile.mkdtemp(prefix="foamcad_bug2479d_"))
    try:
        handoff.export_document_step(env.doc, str(out3), "r1")
        listed = bodies(out3, "model.step")
        check("P_arm" not in listed and "P_hub" not in listed and "Body" in listed,
              f"the default export still leaves the operands out ({listed})")
    except Exception as exc:  # noqa: BLE001
        check(False, f"default export raised {type(exc).__name__}: {exc}")
    try:
        handoff.export_document_step(env.doc, str(out3), "r1", ["Nope"], "x.step")
        check(False, "an unknown name is refused")
    except Exception as exc:  # noqa: BLE001
        check("Nope" in str(exc), f"an unknown name is refused, named ({exc})")
    FoamApp.closeDocument(env.doc.Name)
    hub_3_blades()
    finish("bug2476_2479")


def hub_3_blades():
    """[4] FoamScan's hub_3_blades shape: a revolved hub, a 3-instance CAD.PATTERN.CIRCULAR of a loft blade fused
    to it (Body), part bodies (the hub and a blade, each mirrored twice in XY as FoamScan does) in one group."""
    from _bugfix_env import mm  # noqa: PLC0415
    from foamcad.facade import Quantity  # noqa: PLC0415

    print("[4] BUG-2477: hub + pattern of loft blades + group, default export")
    env = Env("bug2477hub")
    pts = [[mm(x), mm(0), mm(z)] for x, z in ((0, 0), (20, 0), (20, 30), (0, 30), (0, 0))]
    ok = env.run("CAD.CURVE.CREATE", kind="polyline", name="hub_prof0", closed=False, points=pts).succeeded
    ok &= env.run("CAD.REVOLVE", name="P_hub", profile="hub_prof0", axis="Z").succeeded
    for name, x, major, minor, angle in (("blade_s0", 14, 12, 2, 90), ("blade_s1", 100, 7.2, 1.2, 60)):
        ok &= env.run("CAD.SKETCH.CREATE", name=name, plane="YZ", position=[mm(x), mm(0), mm(15)]).succeeded
        ok &= env.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="ellipse", center=[mm(0), mm(0)],
                      major_radius=mm(major), minor_radius=mm(minor), angle=Quantity(angle, "deg")).succeeded
    ok &= env.run("CAD.LOFT", name="P_blade_seed", sections=["blade_s1", "blade_s0"], solid=True, ruled=False).succeeded
    ok &= env.run("CAD.PATTERN.CIRCULAR", base="P_blade_seed", axis="Z", count=3,
                  centre=[mm(0), mm(0), mm(0)], name="P_blade").succeeded
    ok &= env.run("CAD.BOOLEAN.FUSE", base="P_hub", tool="P_blade", name="Body").succeeded
    for src, label in (("P_hub", "B_hub"), ("P_blade_seed", "B_blade")):
        ok &= env.run("CAD.MIRROR", base=src, plane="XY", name=label + "_m").succeeded
        ok &= env.run("CAD.MIRROR", base=label + "_m", plane="XY", name=label).succeeded
    ok &= env.run("CAD.GROUP.ASSIGN", group="hub_3_blades", objects=["B_hub", "B_blade"]).succeeded
    check(ok, "the model builds through the facade")
    out = Path(tempfile.mkdtemp(prefix="foamcad_bug2477hub_"))
    try:
        handoff.export_document_step(env.doc, str(out), "r1")
        side = json.loads((out / "model.step.json").read_text("utf-8"))["bodies"]
        labels = [b["label"] for b in side]
        check("hub_3_blades" not in labels and {"Body", "B_hub", "B_blade"} <= set(labels),
              f"the default export round-trips and lists the bodies, not the group ({labels})")
    except Exception as exc:  # noqa: BLE001
        check(False, f"default export raised {type(exc).__name__}: {exc}")
    FoamApp.closeDocument(env.doc.Name)


main()
