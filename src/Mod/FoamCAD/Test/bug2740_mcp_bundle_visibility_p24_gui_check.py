# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2740 (High; confirmed by the lane's second pass only): MCP-written documents open in the GUI with
their saved visibility (live).

Baseline fault (PLAN-023 L1-006): hole: only the HoleTool cutter shown, Hole result and Box hidden although the saved
App Visibility says the opposite; pocket: everything hidden; split_body: Box, Box001 and Split all shown overlapping.
pull_planar, combine_subtract, pattern_linear and mirror open correctly.
Acceptance (PLAN-024 wave 1, lane 1-H): MCP-written documents open with the same visibility as GUI-written ones
(Hole, Pocket, Split Body, Mirror cases from L1).

Each case is built by a private headless MCP server with the L1 steps and written with workflow_export (as L1 did).
The bundle's model.foamcad is opened with Gui/open_router.open_paths, the function File > Open calls after its native
dialog (agents cannot drive native dialogs). In the opened document every object's view visibility must equal its
saved App Visibility, and (Hole, Pocket, Split) the operation's result must be the one solid shown. BUG-3023: Hole
and Pocket of an MCP recipe build a Body as in the window, so the shown solids are the Body and its tip.
Lane 1-H: Split Body's tool body stays shown in the GUI route too (DIRECT.SPLIT.BODY keeps the tool as a body; lane
1-H diag ``d_gui_ref``: Box hidden, Box001 and Split shown), so for split_body the solids shown must be Box001 and
the split bodies, the GUI-written document's state, not Split alone. BUG-3946: one body per region, Split and Split001.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2740_mcp_bundle_visibility_p24_gui_check.py ...
"""
import sys
import shutil
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def cases(mm):
    box = lambda name, x=0: ("CAD.PRIMITIVE.CREATE", name, dict(kind="box", name=name, length=mm(20), width=mm(20),  # noqa: E731
                                                                 height=mm(20), position=[mm(x), mm(0), mm(0)]))
    return {
        "hole": ([box("Box")], ("CAD.HOLE", "Hole", dict(base="Box", face="Face6", diameter=mm(6),
                                                         end_condition="through_all",
                                                         position=[mm(10), mm(10), mm(20)])), ["Body", "Hole"]),
        "pocket": ([box("Box"), ("CAD.SKETCH.CONSTRAIN", "Sk", dict(name="Sk", width=mm(10), height=mm(10), plane="XY",
                                                                     offset=mm(20)))],
                   ("CAD.POCKET", "Pocket", dict(base="Box", profile="Sk", depth=mm(5))), ["Body", "Pocket"]),
        "split_body": ([box("Box"), box("Box001", 10)], ("DIRECT.SPLIT.BODY", "Split", dict(base="Box", tool="Box001")),
                       ["Box001", "Split", "Split001"]),
        "mirror": ([box("Box")], ("CAD.MIRROR", "Mirror", dict(base="Box", plane="YZ")), None),
    }


def open_bundle(path):
    def go(_doc):
        from Gui import open_router
        return open_router.open_paths([path])
    return go


def visibility(path):
    """None while the stepped open is still running; then the rows of the opened document (and closes it)."""
    def read(_doc):
        import os
        import FoamApp
        import FoamGui
        from Gui import open_session
        if open_session.request_state(path) == "pending":
            return None
        doc = next((FoamApp.getDocument(n) for n in FoamApp.listDocuments()
                    if os.path.normcase(os.path.abspath(FoamApp.getDocument(n).FileName or ""))
                    == os.path.normcase(os.path.abspath(path))), None)
        if doc is None:
            return {"state": open_session.request_state(path)}
        gdoc = FoamGui.getDocument(doc.Name)
        rows = []
        for o in doc.Objects:
            vo = gdoc.getObject(o.Name)
            shape = getattr(o, "Shape", None)
            rows.append({"name": o.Name, "type": o.TypeId, "app": bool(o.Visibility),
                         "view": bool(vo.Visibility) if vo is not None else None,
                         "solid": bool(shape is not None and shape.Solids)})
        FoamApp.closeDocument(doc.Name)
        return rows
    return read


def scenario(live, lane):
    from foamcad.agent.codec import encode
    mm = live.mm
    for case, (setup, op, result) in cases(mm).items():
        out = live.folder / case
        out.mkdir(exist_ok=True)
        if (out / "bundle").exists():  # workflow_export needs an empty directory; a bundle of an earlier run is stale
            shutil.rmtree(out / "bundle")
        h = L.Client(out, tag=case)
        try:
            ok = True
            for name, steps in (("setup", setup), ("op", [op])):
                rev = h.tool("session_status")[0]["revision"]
                wf = [{"command_id": c, "schema_version": 1, "step_id": s, "params": encode(p)} for c, s, p in steps]
                h.tool("workflow_put", name=name, steps=wf, expected_revision=rev)
                r, err = h.tool("workflow_run", name=name, expected_revision=rev)
                ok = ok and not err and bool(isinstance(r, dict) and r.get("ok"))
            exp, err = h.tool("workflow_export", directory=str(out / "bundle"))
        finally:
            h.close()
        model = out / "bundle" / "model.foamcad"
        if not lane.check(ok and not err and model.exists(), "%s: the MCP bundle is written" % case, str(exp)[:200]):
            continue
        live.gui(open_bundle(str(model)))
        rows, end = None, time.monotonic() + 90
        while rows is None and time.monotonic() < end:
            time.sleep(1.0)
            rows = live.gui(visibility(str(model)))
        lane.note("%s opened: %s" % (case, rows))
        if not lane.check(isinstance(rows, list) and rows, "%s: the bundle opens in the GUI" % case, rows):
            continue
        wrong = [r["name"] for r in rows if r["view"] is not None and r["view"] != r["app"]]
        lane.check(not wrong, "%s: every object's view visibility equals its saved App Visibility" % case,
                   "differs: %s" % wrong)
        shown = [r["name"] for r in rows if r["view"] and r["solid"]]
        if result is None:  # mirror opened correctly in L1: the visibility equality is the whole check
            lane.note("%s: solids shown %s" % (case, shown))
            continue
        expected = result if isinstance(result, list) else [result]
        lane.check(sorted(shown) == sorted(expected), "%s: the solids shown are %s, as in the GUI route" % (case, expected),
                   "shown: %s" % shown)


L.run(scenario, "bug2740_mcp_bundle_visibility_p24_gui_check")
