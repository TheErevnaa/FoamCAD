# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-H, BUG-2740 and the T051 InsertAtBar cell: GUI route vs MCP route, object by object (live).

For each case the same commands run twice: in the GUI session (a fresh document of this window) and in a private
headless MCP server whose bundle (workflow_export, as the PLAN-023 L1 lane wrote it) is then opened in this window
with ``Gui/open_router.open_paths`` (File > Open after its native dialog). ``Test/harness/route_diff.py`` compares the
two documents; the check is that no object's App or view visibility differs, and that the geometry agrees.
Cases: the L1 bundles (hole, hole_cbore, pocket, split_body, mirror, pull_planar, combine_subtract, pattern_linear,
chamfer) and a chamfer inserted under an existing Cut with CAD.HISTORY.INSERT (the InsertAtBar cell).
Run: python <gui_slot.py> <token> --runtime b --script Test/bug2740_route_diff_visibility_p24_gui_check.py ...
"""
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from harness import route_diff  # noqa: E402


def cases(mm):
    def box(name, size=20, at=(0, 0, 0)):
        return ("CAD.PRIMITIVE.CREATE", dict(kind="box", name=name, length=mm(size), width=mm(size), height=mm(size),
                                             position=[mm(c) for c in at]))
    hole = dict(name="R", base="B", face="Face6", diameter=mm(6), end_condition="through_all",
                position=[mm(10), mm(10), mm(20)])
    return {
        "hole": [box("B"), ("CAD.HOLE", hole)],
        "hole_cbore": [box("B"), ("CAD.HOLE", dict(hole, hole_type="counterbore", cbore_diameter=mm(10),
                                                   cbore_depth=mm(3)))],
        # OD-A: offset alone puts S on the top face (BUG-2766: offset adds to position; with both S sat 20 mm above it,
        # which the Body Pocket, MCP's default since BUG-3023, refuses as removing no material)
        "pocket": [box("B"), ("CAD.SKETCH.CONSTRAIN", dict(name="S", width=mm(10), height=mm(10), plane="XY",
                                                           offset=mm(20))),
                   ("CAD.POCKET", dict(name="R", base="B", profile="S", depth=mm(5)))],
        "split_body": [box("B"), box("C", at=(10, 0, 0)), ("DIRECT.SPLIT.BODY", dict(name="R", base="B", tool="C"))],
        "mirror": [box("B"), ("CAD.MIRROR", dict(name="R", base="B", plane="YZ"))],
        "pull_planar": [box("B"), ("DIRECT.PULL.PLANAR", dict(base="B", faces=[6], distance=mm(5)))],
        "combine_subtract": [box("B"), box("C", 10, (15, 15, 15)), ("DIRECT.COMBINE.SUBTRACT", dict(base="B", tool="C"))],
        "pattern_linear": [box("B"), box("C", 10, (15, 15, 15)),
                           ("CAD.PATTERN.LINEAR", dict(name="R", base="C", axis="X", count=3, spacing=mm(30)))],
        "chamfer": [box("B"), ("CAD.CHAMFER", dict(name="R", base="B", edges=[1], distance=mm(2)))],
        "insert_chamfer": [box("B"), box("C", 10, (15, 15, 15)), ("DIRECT.COMBINE.SUBTRACT", dict(base="B", tool="C")),
                           ("CAD.HISTORY.INSERT", dict(operation="CAD.CHAMFER", after="B",
                                                       params={"edges": [1], "distance": mm(2)}))],
    }


def capture(name=None, path=None):
    """The capture of the document named *name*, or of the one opened from *path* (None while it opens)."""
    def read(_doc):
        import FoamApp
        from Gui import open_session
        if path is not None and open_session.request_state(path) == "pending":
            return None
        doc = None
        for n in FoamApp.listDocuments():
            d = FoamApp.getDocument(n)
            if (name is not None and n == name) or (path is not None and os.path.normcase(
                    os.path.abspath(d.FileName or "")) == os.path.normcase(os.path.abspath(path))):
                doc = d
        if doc is None:
            return {"missing": open_session.request_state(path) if path else name}
        out = route_diff.capture_document(doc)
        if path is not None:  # the opened bundle; a GUI document stays open, its MCP session lives with it
            FoamApp.closeDocument(doc.Name)
        return out
    return read


def open_bundle(path):
    def go(_doc):
        from Gui import open_router
        return open_router.open_paths([path])
    return go


def scenario(live, lane):
    from foamcad.agent.codec import encode
    mm = live.mm
    for case, steps in cases(mm).items():
        # GUI route: a fresh document of this window, the session attached to it
        made, err = live.c.tool("document_create", name="G" + case.replace("_", ""), pid=os.getpid())
        if not lane.check(not err, "%s: GUI document created" % case, made):
            continue
        live.c.tool("session_attach", session_id=made["session_id"])
        ok = True
        for op, params in steps:
            good, reply = live.ex(op, **params)
            ok = ok and good
            if not good:
                lane.note("%s GUI %s: %s" % (case, op, str(reply)[:300]))
        time.sleep(1.0)
        gui = live.gui(capture(name=made["document"]))
        # MCP route: a private headless server, its bundle opened here
        out = live.folder / case
        out.mkdir(exist_ok=True)
        if (out / "bundle").exists():
            shutil.rmtree(out / "bundle")
        h = L.Client(out, tag=case)
        try:
            rev = h.tool("session_status")[0]["revision"]
            wf = [{"command_id": c, "schema_version": 1, "step_id": "s%d" % i, "params": encode(p)}
                  for i, (c, p) in enumerate(steps)]
            h.tool("workflow_put", name=case, steps=wf, expected_revision=rev)
            r, err = h.tool("workflow_run", name=case, expected_revision=rev)
            ok = ok and not err and bool(isinstance(r, dict) and r.get("ok"))
            exp, err = h.tool("workflow_export", directory=str(out / "bundle"))
        finally:
            h.close()
        model = out / "bundle" / "model.foamcad"
        if not lane.check(ok and model.exists(), "%s: both routes built the model" % case, str(exp)[:200]):
            continue
        live.gui(open_bundle(str(model)))
        mcp, end = None, time.monotonic() + 90
        while mcp is None and time.monotonic() < end:
            time.sleep(1.0)
            mcp = live.gui(capture(path=str(model)))
        if not lane.check(isinstance(mcp, dict) and "objects" in mcp, "%s: the MCP bundle opens" % case, mcp):
            continue
        result = route_diff.compare(gui, mcp, properties=False)
        shown = {route: {n: (o.get("visible"), o.get("gui_visible")) for n, o in cap["objects"].items()}
                 for route, cap in (("gui", gui), ("mcp", mcp))}
        lane.note("%s: route_diff %s; visibility %s; (app, view) %s" % (case, route_diff.summary(result),
                                                                        result["visibility"], shown))
        lane.check(not result["visibility"], "%s: route_diff GUI vs MCP shows no visibility difference" % case,
                   result["visibility"])
        lane.check(not result["geometry"] and not result["only_in_gui"] and not result["only_in_mcp"],
                   "%s: same objects and geometry on both routes" % case, route_diff.summary(result))


L.run(scenario, "bug2740_route_diff_visibility_p24_gui_check", timeout=1500)
