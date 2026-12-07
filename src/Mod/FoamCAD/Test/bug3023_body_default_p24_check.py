# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 OD-A, BUG-3023 / BUG-2836: MCP CAD.PAD, CAD.POCKET and CAD.HOLE default to a Body, as the GUI does.

Owner decision 2026-11-20: a request that leaves ``body`` out builds the PartDesign Body result the Pad, Pocket and
Hole tools build (they send ``body=True``); ``body=False`` keeps the legacy Part result. A Hole a PartDesign Hole
cannot build (several centres, an up-to end, a slot) keeps the Part hole without being refused. OD-A2: a tapped
Hole with its thread takes the Body too (the GUI's Body box covers Tapped), and a Pad / Pocket hides its profile
sketch on both paths (BUG-3283).

Every case runs through the real stdio MCP server (workflow_put / workflow_run on its own document) and is read
back with document_inspect. Run: python Distribution/run_checks.py --filter bug3023_body_default_p24_check
"""
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from mcp_journey_common import Client, Lane, mm, run_recipe, step  # noqa: E402

lane = Lane("bug3023_body_default_p24_check")
OUT = Path(tempfile.mkdtemp(prefix="p24-3023-"))


def box(name="Box"):
    return step("CAD.PRIMITIVE.CREATE", name, kind="box", name=name, length=mm(20), width=mm(20), height=mm(10))


def square(name, offset=0.0, size=10.0):
    return step("CAD.SKETCH.CONSTRAIN", name, name=name, width=mm(size), height=mm(size), plane="XY",
                offset=mm(offset))


def hole(name, **extra):
    params = dict(name=name, base="Box", face="Face6", diameter=mm(4), end_condition="through_all",
                  position=[mm(10), mm(10), mm(10)])
    params.update(extra)
    return step("CAD.HOLE", name, **params)


#: label -> (steps, the result object, its expected type, objects that must exist / must not exist)
CASES = {
    "pad, body left out": ([square("S"), step("CAD.PAD", "Pad", profile="S", length=mm(5), name="Pad")],
                           "Pad", "PartDesign::Pad", {"Body"}, set()),
    "pad, body=False": ([square("S"), step("CAD.PAD", "Pad", profile="S", length=mm(5), name="Pad", body=False)],
                        "Pad", "Part::Extrusion", set(), {"Body"}),
    "pocket, body left out": ([box(), square("S", 10.0), step("CAD.POCKET", "Pocket", base="Box", profile="S",
                                                               depth=mm(3), name="Pocket")],
                              "Pocket", "PartDesign::Pocket", {"Body"}, {"PocketTool"}),
    "pocket, body=False": ([box(), square("S", 10.0), step("CAD.POCKET", "Pocket", base="Box", profile="S",
                                                            depth=mm(3), name="Pocket", body=False)],
                           "Pocket", "Part::Cut", {"PocketTool"}, {"Body"}),
    "hole, body left out": ([box(), hole("Hole")], "Hole", "PartDesign::Hole", {"Body"}, {"HoleTool"}),
    "counterbore hole, body left out": ([box(), hole("Hole", hole_type="counterbore", cbore_diameter=mm(8),
                                                     cbore_depth=mm(2))],
                                        "Hole", "PartDesign::Hole", {"Body"}, {"HoleTool"}),
    "hole, body=False": ([box(), hole("Hole", body=False)], "Hole", "Part::Cut", {"HoleTool"}, {"Body"}),
    "hole with two centres keeps the Part hole": (
        [box(), hole("Hole", position=None, positions=[[mm(5), mm(5), mm(10)], [mm(15), mm(15), mm(10)]])],
        "Hole", "Part::Cut", {"HoleTool"}, {"Body"}),
    "hole up to a face keeps the Part hole": (
        [box(), box("Stop"), hole("Hole", end_condition="up_to_surface", up_to="Stop.Face5")],
        "Hole", "Part::Cut", {"HoleTool"}, {"Body"}),
    # OD-A2: the GUI's Body box covers Tapped (its panel sends the thread), so MCP builds the Body Hole too
    "tapped hole with its thread, body left out": ([box(), hole("Hole", hole_type="tapped", thread="M6x1.0",
                                                                 diameter=mm(5))],
                                                   "Hole", "PartDesign::Hole", {"Body"}, {"HoleTool"}),
    "tapped hole, body=False": ([box(), hole("Hole", hole_type="tapped", thread="M6x1.0", diameter=mm(5),
                                             body=False)], "Hole", "Part::Cut", {"HoleTool"}, {"Body"}),
}

#: BUG-3283 (OD-A2): a Body Pad / Pocket hides its profile sketch, as the stock PartDesign tools do
HIDDEN = {"pad, body left out": "S", "pocket, body left out": "S", "pad, body=False": "S",
          "pocket, body=False": "S"}


def clean(params):
    return {k: v for k, v in params.items() if v is not None}


for n, (label, (steps, result, kind, present, absent)) in enumerate(CASES.items()):
    for s in steps:
        s["params"] = clean(s["params"])
    client = Client(OUT / ("case%d" % n), checkpoints=False)
    try:
        run, error = run_recipe(client, "c%d" % n, steps, lane, label)
        objects = {o["id"]: o for o in client.tool("document_inspect")[0]["objects"]}
        got = objects.get(result, {})
        lane.check(got.get("type") == kind and got.get("solids", 1) >= 0,
                   "%s: %s is a %s" % (label, result, kind), got.get("type"))
        lane.check(present <= set(objects) and not (absent & set(objects)),
                   "%s: objects %s present, %s absent" % (label, sorted(present), sorted(absent)), sorted(objects))
        if label in HIDDEN:
            sketch = objects.get(HIDDEN[label], {})
            lane.check(sketch.get("visible") is False and got.get("visible") is not False,
                       "%s: the profile %s is hidden, the result shown (BUG-3283)" % (label, HIDDEN[label]),
                       (sketch.get("visible"), got.get("visible")))
    finally:
        client.close()

code = lane.finish(OUT)
sys.stdout.flush()
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(code)
