# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-H, BUG-2740 (High): a model built and saved without a GUI has the visibility a GUI-built one has.

Baseline fault (PLAN-023 L1, 0-E): MCP-written bundles opened in the GUI with the wrong visibility (hole, hole_cbore,
pocket, split_body). Two causes, both on the headless side:
1. Op time: in the GUI the boolean/extrusion view providers (and the worker replica, BUG-2247) hide a new feature's
   consumed inputs; a headless facade hid nothing, so the box under a hole stayed shown.
2. Save time: a headless save writes no ``GuiDocument.xml``; the GUI then opened the file with view-provider defaults
   (hole: body hidden, tool shown) whatever the saved App ``Visibility`` said.

The GUI reference below is what the same commands give through the GUI route (lane 1-H diag ``d_gui_ref``, PLAN-024
W1/H). Acceptance: every case's new objects have the GUI's visibility, and DOC.SAVE_AS writes a ``GuiDocument.xml``
whose view-provider ``Visibility`` matches each object's.
Run: python Distribution/run_checks.py --filter bug2740_headless_visibility_p24_check
"""
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, check, finish, mm  # noqa: E402

try:
    from foamcad.prep.handlers import register_all as register_prep  # DOC.SAVE_AS lives with the prep ops
except ImportError:  # pragma: no cover
    register_prep = None


def box(env, name, size, at=(0, 0, 0)):
    env.run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(size), width=mm(size), height=mm(size),
            position=[mm(c) for c in at])


# case -> (steps, {object name or None for "the one new object of this type": visible in the GUI reference})
CASES = {
    "hole": (lambda e: (box(e, "B", 20), e.run("CAD.HOLE", name="R", base="B", face="Face6", diameter=mm(6),
                                                end_condition="through_all", position=[mm(10), mm(10), mm(20)])),
             {"B": False, "Body": True, "HoleSketch": False, "R": True}),  # BUG-3023: a Body Hole now
    "hole_cbore": (lambda e: (box(e, "B", 20), e.run(
        "CAD.HOLE", name="R", base="B", face="Face6", diameter=mm(6), end_condition="through_all",
        position=[mm(10), mm(10), mm(20)], hole_type="counterbore", cbore_diameter=mm(10), cbore_depth=mm(3))),
        {"B": False, "Body": True, "HoleSketch": False, "R": True}),
    "pocket": (lambda e: (box(e, "B", 20), e.run("CAD.SKETCH.CONSTRAIN", name="S", width=mm(10), height=mm(10),
                                                  plane="XY", offset=mm(20)),  # BUG-2766: offset now adds to position
                          e.run("CAD.POCKET", name="R", base="B", profile="S", depth=mm(5))),
               # BUG-3023: a Body Pocket now; BUG-3283 (OD-A2): it hides S, as the stock PartDesign Pocket does
               {"B": False, "S": False, "Body": True, "R": True}),
    "split_body": (lambda e: (box(e, "B", 20), box(e, "C", 20, (10, 0, 0)),
                              e.run("DIRECT.SPLIT.BODY", name="R", base="B", tool="C")),
                   {"B": False, "C": True, "R": True}),
    "mirror": (lambda e: (box(e, "B", 20), e.run("CAD.MIRROR", name="R", base="B", plane="YZ")),
               {"B": True, "R": True}),
    "pull_planar": (lambda e: (box(e, "B", 20), e.run("DIRECT.PULL.PLANAR", base="B", faces=[6], distance=mm(5))),
                    {"B": False, "Pull": True}),
    "combine_subtract": (lambda e: (box(e, "B", 20), box(e, "C", 10, (15, 15, 15)),
                                    e.run("DIRECT.COMBINE.SUBTRACT", base="B", tool="C")),
                         {"B": False, "C": False, "Cut": True}),
    "pattern_linear": (lambda e: (box(e, "B", 20), box(e, "C", 10, (15, 15, 15)),
                                  e.run("CAD.PATTERN.LINEAR", name="R", base="C", axis="X", count=3, spacing=mm(30))),
                       {"B": True, "C": False, "R": True}),
    # the PLAN-023A T051 InsertAtBar cell: a chamfer inserted under an existing Cut is the Cut's new Base, which
    # the GUI hides (audit A4-tree: "Chamfer.Visibility gui False vs mcp True")
    "insert_chamfer": (lambda e: (box(e, "B", 20), box(e, "C", 10, (15, 15, 15)),
                                  e.run("DIRECT.COMBINE.SUBTRACT", base="B", tool="C"),
                                  e.run("CAD.HISTORY.INSERT", operation="CAD.CHAMFER", after="B",
                                        params={"edges": [1], "distance": mm(2)})),
                       {"B": False, "C": False, "Chamfer": False, "Cut": True}),
    "chamfer": (lambda e: (box(e, "B", 20), e.run("CAD.CHAMFER", name="R", base="B", edges=[1], distance=mm(2))),
                {"B": False, "R": True}),
}

folder = Path(tempfile.mkdtemp(prefix="p24_2740_"))
for case, (steps, expected) in CASES.items():
    env = Env("P24Vis" + case.replace("_", ""))
    if register_prep is not None:
        try:
            register_prep(env.facade)
        except Exception:  # noqa: BLE001 - already registered by another family
            pass
    steps(env)
    seen = {o.Name: bool(o.Visibility) for o in env.doc.Objects if o.TypeId != "App::Origin"}
    wrong = {n: seen.get(n) for n, v in expected.items() if seen.get(n) is not v}
    print(f"    {case}: {seen}")
    check(not wrong, f"{case}: headless visibility matches the GUI route (wrong: {wrong})")

    path = folder / f"{case}.foamcad"
    r = env.run("DOC.SAVE_AS", path=str(path))
    check(r.succeeded, f"{case}: DOC.SAVE_AS committed ({r.message if not r.succeeded else 'ok'})")
    from foamcad.publish.foammesh_container import open_document_zip  # a .foamcad is sealed (F10)

    with open_document_zip(path) as archive:
        xml = archive.read("GuiDocument.xml").decode("utf-8") if "GuiDocument.xml" in archive.namelist() else ""
    saved = {m.group(1): m.group(2) == "true" for m in re.finditer(
        r'<ViewProvider name="([^"]+)".*?name="Visibility"[^>]*><Bool value="(\w+)"', xml, re.S)}
    check(bool(xml) and all(saved.get(n) == v for n, v in seen.items()),
          f"{case}: the saved file carries the view state of every object ({saved if xml else 'no GuiDocument.xml'})")
finish("bug2740_headless_visibility_p24_check")
