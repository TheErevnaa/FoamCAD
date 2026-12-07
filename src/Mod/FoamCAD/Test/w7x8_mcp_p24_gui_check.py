# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X8: the GUI paths of the lane J MCP defects, driven through the MCP input tools in the live window
(run with Distribution/gui_slot.py; the session record is the result).

BUG-3453 (W7-R-J-002): Auto-Classify (PUB.IFC_CLASSIFY) on a document with a sphere was refused with "TypeError:
undefined curve type" (the sphere's pole edges have no curve); now it classifies, Done commits one undo step and
Esc cancels with none. BUG-3454 (W7-R-J-003): CAD.BIM.ELEMENT.SET and CAD.BIM.IFC_ELEMENTS take "IfcWall" on a
wall (W7-X5 ifc_class), checked again here on the element set route.
BUG-3452 (DOC.SAVE_AS with a shared checkpoint folder) has no GUI path: a window's checkpoints are per document; it
is checked over MCP by Test/w7x8_mcp_check.py.
P24-W7X8-001: Apply Mate References (CAD.ASSEMBLY.MATEREF.APPLY) on App::Part components with references named on
the parts was refused with "cannot determine type of null shape"; now it mates them in one undo step.
P24-W7X8-003: Replace NURBS (DIRECT.REPLACE_FACE.NURBS) on the lateral face of a closed loft was refused with the
kernel's "Geom_BSplineSurface::InsertUKnots"; now Done replaces it in one undo step and Esc cancels with none.
"""

import time

import p24_live as L

NAME = "w7x8_mcp_p24_gui_check"


def _notices(doc=None):
    from Gui.notices import NOTICES
    return [(n.level, n.text) for n in NOTICES.items]


def scenario(live, lane):
    def section(label, fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - one broken section is a failed check, the rest still run
            lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
        try:
            live.esc_to_idle()
        except Exception:  # noqa: BLE001
            pass

    def wait_said(mark, *words, seconds=30.0):
        end = time.monotonic() + seconds
        while True:
            texts = [t for _lvl, t in (live.gui(_notices) or [])[mark:]]
            hits = [t for t in texts if all(w.lower() in t.lower() for w in words)]
            if hits or time.monotonic() > end:
                return hits, texts
            time.sleep(0.4)

    ok, v = live.ex("CAD.PRIMITIVE.CREATE", kind="sphere", name="XSph", radius=live.mm(8))
    lane.check(ok, "fixture sphere", str(v)[:200])
    ok, v = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="WallA", length=live.mm(3000), width=live.mm(200),
                    height=live.mm(2500), position=[live.mm(100), live.mm(0), live.mm(0)])
    lane.check(ok, "fixture box labelled as a wall", str(v)[:200])

    def classify_gui():
        live.esc_to_idle()
        live.gui(lambda doc: __import__("FoamGui").Selection.clearSelection())
        u0 = live.undo() or 0
        mark = len(live.gui(_notices))
        live.open_tool("FoamCAD_IfcClassify", wait_ms=2000)
        panel = live.panel()
        lane.check(bool(panel.get("fields")), "Auto-Classify opens its options panel", panel.get("objectName"))
        r = live.done(u0)
        hits, texts = wait_said(mark, "classif")
        refused = [t for t in texts if "refused" in t.lower() or "typeerror" in t.lower()]
        lane.check(not refused, "BUG-3453: Auto-Classify with a sphere in the document is not refused", texts[-4:])
        lane.check(r["undo"] == u0 + 1, "BUG-3453: Done commits exactly one undo step", r)
        stored = live.gui(lambda doc: getattr(doc.getObject("WallA"), "IfcClass", None))
        lane.check(stored == "IfcWall", "BUG-3453: the wall-labelled box got IfcClass IfcWall", stored)
        sph = live.gui(lambda doc: getattr(doc.getObject("XSph"), "IfcClass", None))
        lane.check(not sph, "the sphere fits no class and stays a proxy (no IfcClass written)", sph)
        lane.check(r["esc"] is not None and r["undo_esc"] == r["undo"], "Esc to idle after Done adds no step", r)
        summary = [t for t in hits if "refused" not in t.lower() and "rolled back" not in t.lower()]
        lane.check(bool(summary), "the status bar reports the classification", texts[-3:])

    def classify_esc():
        live.esc_to_idle()
        u0 = live.undo() or 0
        live.open_tool("FoamCAD_IfcClassify", wait_ms=2000)
        opened = bool(live.panel().get("fields"))
        presses = live.esc_to_idle()
        lane.check(opened and presses == 1, "Auto-Classify: one Esc cancels the panel", presses)
        lane.check((live.undo() or 0) == u0, "Esc adds no undo step", "%s -> %s" % (u0, live.undo()))

    def classify_mcp():
        ok, v = live.ex("PUB.IFC_CLASSIFY", overwrite=True)
        lane.check(ok, "BUG-3453: PUB.IFC_CLASSIFY {overwrite} over MCP with a sphere commits", str(v)[:300])
        lane.check("TypeError" not in str(v), "no Python exception text in the reply", str(v)[:300])

    def element_set():
        ok, v = live.ex("CAD.BIM.WALL", start=[live.mm(0)] * 3, end=[live.mm(3000), live.mm(5000), live.mm(0)],
                        label="XW8")
        lane.check(ok, "fixture BIM wall", str(v)[:200])
        wall = live.gui(lambda doc: next((o.Name for o in doc.Objects if o.Label == "XW8"), "XW8"))
        ok, v = live.ex("CAD.BIM.ELEMENT.SET", element=wall, ifc_type="IfcWall")
        got = live.gui(lambda doc: getattr(doc.getObject(wall), "IfcType", None))
        lane.check(ok and got == "Wall", "BUG-3454: CAD.BIM.ELEMENT.SET takes ifc_type IfcWall (stored 'Wall')",
                   "%s; IfcType=%r" % (str(v)[:200], got))
        ok, v = live.ex("CAD.BIM.IFC_ELEMENTS", elements=[{"object": wall, "ifc_type": "IfcWall"}])
        lane.check(ok, "BUG-3454: CAD.BIM.IFC_ELEMENTS takes ifc_type IfcWall", str(v)[:200])

    def mate_apply():
        steps = [("CAD.PRIMITIVE.CREATE", dict(kind="box", name="MB1", length=live.mm(30), width=live.mm(20),
                                               height=live.mm(10), position=[live.mm(0), live.mm(400), live.mm(0)])),
                 ("CAD.PRIMITIVE.CREATE", dict(kind="box", name="MB2", length=live.mm(20), width=live.mm(20),
                                               height=live.mm(10), position=[live.mm(60), live.mm(400), live.mm(0)])),
                 ("CAD.COMPONENT.CREATE", dict(label="MPart1", name="MP1", objects=["MB1"])),
                 ("CAD.COMPONENT.CREATE", dict(label="MPart2", name="MP2", objects=["MB2"])),
                 ("CAD.ASSEMBLY.CREATE", dict(name="MAsm")),
                 ("CAD.ASSEMBLY.INSERT", dict(assembly="MAsm", source="MP1", name="M1Link", fix_first=True)),
                 ("CAD.ASSEMBLY.INSERT", dict(assembly="MAsm", source="MP2", name="M2Link")),
                 ("CAD.ASSEMBLY.MATEREF.SET", dict(part="MP1", element="Face2", name="seat")),
                 ("CAD.ASSEMBLY.MATEREF.SET", dict(part="MP2", element="Face1", name="seat"))]
        for op, params in steps:
            ok, v = live.ex(op, **params)
            lane.check(ok, "fixture %s %s" % (op, params.get("name") or params.get("label") or ""), str(v)[:200])
        live.esc_to_idle()
        live.select("M2Link")
        u0 = live.undo() or 0
        n0 = live.gui(lambda doc: len(doc.Objects))
        mark = len(live.gui(_notices))
        live.open_tool("FoamCAD_MateReferenceApply", wait_ms=2000)
        f = live.field("targets") or {}
        lane.check("M2Link" in str(f.get("value")), "Apply Mate References takes the selected component", f)
        r = live.done(u0)
        texts = [t for _lvl, t in (live.gui(_notices) or [])[mark:]]
        refused = [t for t in texts if "refused" in t.lower() or "null shape" in t.lower()]
        lane.check(not refused, "P24-W7X8-001: Apply Mate References on App::Part components is not refused",
                   texts[-3:])
        lane.check(r["undo"] == u0 + 1, "P24-W7X8-001: Done commits exactly one undo step", r)
        n1 = live.gui(lambda doc: len(doc.Objects))
        lane.check(n1 > n0, "P24-W7X8-001: the mate on the shared reference is added", "%s -> %s" % (n0, n1))
        lane.check(r["undo_esc"] == r["undo"], "Esc to idle after Done adds no step", r)

    def nurbs_replace():
        def ring(name, z, d=0.0):
            return ("CAD.CURVE.CREATE", dict(kind="spline", name=name, closed=True, points=[
                [live.mm(-200), live.mm(0), live.mm(z)], [live.mm(-180 + d), live.mm(-0.6 * d), live.mm(z)],
                [live.mm(-180 + d), live.mm(10 + 0.6 * d), live.mm(z)], [live.mm(-200 - d), live.mm(10 + 0.6 * d),
                                                                         live.mm(z)]]))
        steps = [ring("NR0", 0), ring("NR1", 20), ring("NRm", 10, 0.5),
                 ("CAD.LOFT", dict(sections=["NR0", "NR1"], solid=True, name="NLoftS")),
                 ("CAD.LOFT", dict(sections=["NR0", "NRm", "NR1"], solid=False, name="NLoftR"))]
        for op, params in steps:
            ok, v = live.ex(op, **params)
            lane.check(ok, "fixture %s %s" % (op, params.get("name")), str(v)[:200])
        names = live.gui(lambda doc: {o.Name for o in doc.Objects})
        base = "NLoftS" if "NLoftS" in names else next((n for n in names if n.startswith("NLoftS")), "NLoftS")
        rep = "NLoftR" if "NLoftR" in names else next((n for n in names if n.startswith("NLoftR")), "NLoftR")
        for esc in (True, False):
            live.esc_to_idle()
            live.select(base + ".Face1", rep + ".Face1")
            u0 = live.undo() or 0
            mark = len(live.gui(_notices))
            live.open_tool("FoamCAD_DirectReplaceFaceNurbs", wait_ms=2000)
            f = live.field("replacement_ref") or {}
            if esc:
                opened = bool(live.panel().get("fields"))
                presses = live.esc_to_idle()
                lane.check(opened and presses == 1, "Replace NURBS: one Esc cancels the panel", presses)
                lane.check((live.undo() or 0) == u0, "Replace NURBS: Esc adds no undo step",
                           "%s -> %s" % (u0, live.undo()))
                continue
            lane.check(rep + ".Face1" in str(f.get("value")), "Replace NURBS takes the second picked face", f)
            r = live.done(u0)
            texts = [t for _lvl, t in (live.gui(_notices) or [])[mark:]]
            leaked = [t for t in texts if "geom_bspline" in t.lower() or "refused" in t.lower()]
            lane.check(not leaked, "P24-W7X8-003: Replace NURBS on a closed loft's face is not refused", texts[-3:])
            lane.check(r["undo"] == u0 + 1, "P24-W7X8-003: Done commits exactly one undo step", r)
            made = live.gui(lambda doc: [o.Name for o in doc.Objects if o.Name.startswith("ReplaceFaceNURBS")])
            lane.check(bool(made), "P24-W7X8-003: the replace node is in the model", made)
            lane.check(r["undo_esc"] == r["undo"], "Esc to idle after Done adds no step", r)

    section("auto-classify done", classify_gui)
    section("auto-classify esc", classify_esc)
    section("auto-classify mcp", classify_mcp)
    section("element set", element_set)
    section("apply mate references", mate_apply)
    section("replace nurbs", nurbs_replace)


L.run(scenario, NAME, timeout=600)
