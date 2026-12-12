# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X6: the GUI tool and its MCP twin leave the same model, driven through the MCP input tools in the
live window (run with Distribution/gui_slot.py; the session record is the result).

BUG-3409 MCP isolate=false alone = Exit Isolation; BUG-3440 a World datum plane's Offset; BUG-3441 an MCP hole depth
alone is blind, BUG-3443 the Hole panel's Blind depth is typed in; BUG-3442 Move Body's body-only Pivot is the
origin (the MCP default); BUG-3447 ASSEMBLY.INSERT {document, object} with the name open twice; BUG-3345 ellipse
internal geometry; BUG-3359..3362 Draft array link, path count, arc face, label type; BUG-3386 Place over MCP after
a GUI Place in a second document of the same names; BUG-3388 a second Make Drawing with nothing selected.
"""

import os
import time

import FoamApp as App
import p24_live as L

NAME = "w7x6_parity_p24_gui_check"


def _by_label(label):
    def f(doc):
        return next((o.Name for o in doc.Objects if o.Label == label), None)
    return f


def _visible(names):
    def f(doc):
        return {n: bool(doc.getObject(n).Visibility) for n in names if doc.getObject(n) is not None}
    return f


def _clear(doc=None):
    import FoamGui
    FoamGui.Selection.clearSelection()
    return True


def _arm(name):
    def f(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        g = FoamGui.getDocument(doc.Name)
        if g.getInEdit() is not None:
            g.resetEdit()
        g.setEdit(name)
        v = g.ActiveView
        animated = v.isAnimationEnabled()
        v.setAnimationEnabled(False)  # a turn still running moves the camera set below
        v.viewTop()
        v.setAnimationEnabled(animated)
        v.setCameraType("Orthographic")
        v.getCameraNode().height.setValue(60)
        v.getCameraNode().position.setValue(0, 0, 100)
        return True
    return f


def _leave_edit(doc):
    import FoamGui
    g = FoamGui.getDocument(doc.Name)
    if g is not None and g.getInEdit() is not None:
        g.resetEdit()
    return True


def _fit(doc):
    import FoamGui
    v = FoamGui.getDocument(doc.Name).ActiveView
    v.viewAxonometric()
    v.fitAll()
    return True


def _activate(name):
    def f(doc=None):
        import FoamGui
        App.setActiveDocument(name)
        FoamGui.setActiveDocument(name)
        return App.ActiveDocument.Name
    return f


def _created(reply):
    """Object names in a reply's ``created`` list (entries 'object:Name' or {kind, identifier})."""
    out = []
    for e in (reply or {}).get("created") or [] if isinstance(reply, dict) else []:
        if isinstance(e, dict):
            if e.get("kind", "object") == "object":
                out.append(e.get("identifier"))
        elif str(e).startswith("object:"):
            out.append(str(e).split(":", 1)[1])
    return out


def _find(value, key):
    """The first value of *key* anywhere in a nested reply."""
    if isinstance(value, dict):
        if key in value:
            return value[key]
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            found = _find(item, key)
            if found is not None:
                return found
    return None


def _messages(live):
    p = live.panel() or {}
    return [m.get("text") if isinstance(m, dict) else m for m in p.get("messages") or []]


def scenario(live, lane):
    mm = live.mm
    main = live.made

    def section(label, fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - one broken section is a failed check, the rest still run
            lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
        try:
            live.c.tool("session_attach", session_id=main["session_id"])
            live.gui(_activate(main["document"]))
            live.esc_to_idle()
            live.gui(_leave_edit)
        except Exception:  # noqa: BLE001
            pass

    def box(name, x=0.0, size=20.0):
        ok, v = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(size), width=mm(size),
                        height=mm(size), position=[mm(x), mm(0), mm(0)])
        found = live.gui(_by_label(name))
        if not ok or found is None:
            raise RuntimeError("box %s: %s" % (name, str(v)[:300]))
        return found

    def choose(key, label):
        """Pick *label* in the combo field *key*: a click opens it, the arrows move, Return takes it."""
        name, f = live.scroll_to(key)
        if f is None:
            return False
        items = f.get("items") or []
        if label not in items or f.get("value") not in items:
            lane.note("combo %s: %r / %r not in %s" % (key, label, f.get("value"), items))
            return False
        at = live.inside(f, live.geometry(name).get("width") or 270)
        for attempt in range(3):
            current = (live.field(key) or {}).get("value")
            if current == label:
                return True
            live.ptr(action="click", widget=name, point=at, wait_ms=900)  # opens the list
            if attempt == 0:
                live.ptr(action="click", item=label, wait_ms=900)  # the entry in the open list
            else:  # keyboard: close the list, keep the focus, step the value
                live.keys("Escape", wait_ms=400)
                steps = items.index(label) - items.index(current)
                live.keys(*(["Down" if steps > 0 else "Up"] * abs(steps)), wait_ms=500)
            time.sleep(0.4)
        return (live.field(key) or {}).get("value") == label

    # ---- BUG-3409: isolate=false over MCP = Exit Isolation ----------------------------------------------------
    def isolation():
        names = [box("XIA"), box("XIB", 40), box("XIC", 80)]
        live.gui(_fit)
        live.esc_to_idle()
        live.select(names[0])
        live.open_tool("FoamCAD_IsolateSelection", wait_ms=2000)
        time.sleep(0.8)
        hidden = live.gui(_visible(names))
        lane.check(hidden == {names[0]: True, names[1]: False, names[2]: False}, "GUI Isolate hides the others",
                   hidden)
        ok, v = live.ex("CAD.VISIBILITY.SET", isolate=False)
        mcp = live.gui(_visible(names))
        lane.check(ok and all(mcp.values()), "BUG-3409: MCP isolate=false alone shows what the isolate hid",
                   "%s %s" % (mcp, str(v)[:200] if not ok else ""))
        live.select(names[0])
        live.open_tool("FoamCAD_IsolateSelection", wait_ms=2000)
        time.sleep(0.8)
        live.gui(_clear)
        live.open_tool("FoamCAD_ExitIsolation", wait_ms=2000)
        time.sleep(0.8)
        gui = live.gui(_visible(names))
        lane.check(gui == mcp, "BUG-3409: Exit Isolation leaves the same bodies visible as the MCP call",
                   "gui=%s mcp=%s" % (gui, mcp))
        ok, v = live.ex("CAD.VISIBILITY.SET", isolate=False)
        lane.check(not ok and "nothing is isolated" in str(v), "BUG-3409: with nothing isolated MCP says why",
                   str(v)[:300])
        live.ex("CAD.VISIBILITY.SET", objects=names, visible=False)

    # ---- BUG-3440: Datum on World with an Offset --------------------------------------------------------------
    def datum():
        live.gui(_clear)
        before = set(live.gui(lambda d: [o.Name for o in d.Objects]))
        u = live.undo()
        live.open_tool("FoamCAD_CreateDatum", wait_ms=2000)
        time.sleep(0.8)
        f = live.field("offset")
        lane.check(f is not None and f.get("visible") is not False, "BUG-3440: Offset is shown for a World plane",
                   f)
        out, err = live.set_field("offset", "7")
        lane.check(not err, "BUG-3440: Offset takes a typed 7", str(out)[:200])
        live.commit("Done", wait_ms=3000)
        live.wait_closed(10)
        time.sleep(0.8)
        made = [n for n in live.gui(lambda d: [o.Name for o in d.Objects]) if n not in before]
        gui_z = live.gui(lambda d: [round(d.getObject(n).Placement.Base.z, 6) for n in made
                                    if "Plane" in d.getObject(n).TypeId])
        lane.check(live.undo() - u == 1, "BUG-3440: Done commits 1 undo step", "undo+%s" % (live.undo() - u))
        ok, v = live.ex("CAD.DATUM.CREATE", kind="plane", plane="XY", position=[mm(0), mm(0), mm(0)], offset=mm(7),
                        name="XDatumMcp")
        mcp = live.gui(lambda d: [round(o.Placement.Base.z, 6) for o in d.Objects if o.Label == "XDatumMcp"])
        lane.check(ok and gui_z == [7.0] and mcp == [7.0],
                   "BUG-3440: the GUI World plane with Offset 7 and the MCP position+offset call both sit at z=7",
                   "gui=%s mcp=%s %s" % (gui_z, mcp, "" if ok else str(v)[:200]))

    # ---- BUG-3441 / BUG-3443: hole depth -----------------------------------------------------------------------
    def hole():
        mcp_box, gui_box = box("XHM", 200), box("XHG", 240)
        live.gui(_fit)
        ok, v = live.ex("CAD.HOLE", base=mcp_box, face="Face6", diameter=mm(4), depth=mm(5))
        vol = live.gui(lambda d: [round(o.Shape.Volume, 3) for o in d.Objects
                                  if o.Visibility and hasattr(o, "Shape") and o.Shape.Solids
                                  and o.Shape.BoundBox.XMin > 199 and o.Shape.BoundBox.XMax < 221
                                  and o.TypeId == "PartDesign::Body"])
        removed = 8000.0 - (vol[0] if vol else 8000.0)
        lane.check(ok and 0 < removed < 0.6 * 3.14159 * 4 * 20,
                   "BUG-3441: MCP depth=5 without end_condition cuts a blind hole (removed %.1f mm3)" % removed,
                   str(v)[:200] if not ok else vol)
        live.select(gui_box + ".Face6")
        u = live.undo()
        live.open_tool("FoamCAD_Hole", wait_ms=2000)
        time.sleep(0.8)
        lane.check(choose("end_condition", "Blind"), "Hole panel: End condition Blind chosen",
                   live.field("end_condition"))
        live.set_field("diameter", "4")
        out, err = live.set_field("depth", "5")
        f = live.field("depth") or {}
        dock = live.panel().get("objectName")
        lane.note("depth field rect %s dock %s width %s" % (f.get("rect"), dock, live.geometry(dock).get("width")))
        lane.check(not err and live.shows(f.get("value"), "5"),
                   "BUG-3443: the Blind depth field is reached and takes a typed 5", "%s %s" % (str(out)[:200], f))
        live.commit("Done", wait_ms=4000)
        time.sleep(1.5)
        lane.check(live.undo() - u == 1, "Hole: Done commits 1 undo step", "undo+%s" % (live.undo() - u))
        live.esc_to_idle()
        gvol = live.gui(lambda d: [round(o.Shape.Volume, 3) for o in d.Objects
                                   if o.Visibility and hasattr(o, "Shape") and o.Shape.Solids
                                   and o.Shape.BoundBox.XMin > 239 and o.Shape.BoundBox.XMax < 261
                                   and o.TypeId == "PartDesign::Body"])
        lane.check(bool(gvol) and abs((8000.0 - gvol[0]) - removed) < 0.5,
                   "BUG-3441: the GUI Blind hole (dia 4, depth 5) removes what the MCP depth-only call removed",
                   "gui=%s mcp_removed=%.3f" % (gvol, removed))

    # ---- BUG-3442: Move Body pivot ------------------------------------------------------------------------------
    def move_body():
        target = box("XMV", 300)
        live.select(target)
        live.open_tool("FoamCAD_DirectMoveBody", wait_ms=2000)
        time.sleep(0.8)
        pivot = (live.field("pivot") or {}).get("value")
        anchors = [(live.field("anchor_" + a) or {}).get("value") for a in "xyz"]
        lane.check(pivot == "Centre" and [float(str(a).split()[0]) for a in anchors] == [10.0, 10.0, 10.0],
                   "BUG-3442: with only the body picked the panel's Pivot is Centre and it fills the anchor with the "
                   "body centre (sent explicitly; the MCP default stays the origin, documented)",
                   "pivot=%r anchors=%s" % (pivot, anchors))
        live.esc_to_idle()
        live.select(target + ".Face6")
        live.open_tool("FoamCAD_DirectMoveBody", wait_ms=2000)
        time.sleep(0.8)
        pivot = (live.field("pivot") or {}).get("value")
        lane.check(str(pivot).startswith("Selected"), "BUG-3442: with a face picked the Pivot is that face (the GUI "
                   "then sends it as anchor)", pivot)

    # ---- BUG-3447: ASSEMBLY.INSERT with the name open in two documents -----------------------------------------
    def insert():
        src = box("XIS", 400)
        made, err = live.c.tool("document_create", name="X6Other", pid=os.getpid())
        if err:
            raise RuntimeError("document_create: %s" % made)
        other = made["document"]
        live.c.tool("session_attach", session_id=made["session_id"])
        live.gui(_activate(other))
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="XIS", length=mm(5), width=mm(5), height=mm(5))
        twin = live.gui(lambda d: [o.Name for o in App.getDocument(other).Objects])
        lane.note("second document %s holds %s" % (other, twin))
        live.c.tool("session_attach", session_id=main["session_id"])
        live.gui(_activate(main["document"]))
        ok, v = live.ex("CAD.ASSEMBLY.CREATE", name="XAsmIns")
        asm = live.gui(_by_label("XAsmIns"))
        plain_ok, plain = live.ex("CAD.ASSEMBLY.INSERT", assembly=asm, source=src)
        lane.note("BUG-3447: plain name open in two documents: ok=%s %s" % (plain_ok, str(plain)[:300]))
        ok, v = live.ex("CAD.ASSEMBLY.INSERT", assembly=asm, source={"document": main["document"], "object": src})
        linked = live.gui(lambda d: [getattr(o.LinkedObject, "Document", None) and o.LinkedObject.Document.Name
                                     for o in d.Objects if o.TypeId == "App::Link"
                                     and getattr(o.LinkedObject, "Name", "") == src])
        lane.check(ok and main["document"] in linked,
                   "BUG-3447: {document: this document, object} inserts this document's object",
                   "%s %s" % (linked, "" if ok else str(v)[:300]))
        live.gui(lambda d: App.closeDocument(other))

    # ---- BUG-3345: Sketcher ellipse internal geometry ------------------------------------------------------------
    def sketch():
        live.ex("CAD.SKETCH.CREATE", name="XSM", plane="XY")
        ok, v = live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="XSM", geometry="ellipse", center=[mm(0), mm(0)],
                        major_radius=mm(10), minor_radius=mm(5))
        xsm = live.gui(_by_label("XSM"))

        def count(name):
            return live.gui(lambda d: len(d.getObject(name).Geometry))

        mcp = count(xsm)
        live.ex("CAD.SKETCH.CREATE", name="XSG", plane="XY")
        xsg = live.gui(_by_label("XSG"))
        live.esc_to_idle()
        live.gui(_arm(xsg))
        time.sleep(0.4)
        live.open_tool("Sketcher_CreateEllipseByCenter", wait_ms=1500)
        time.sleep(0.5)
        for p in ((0, 0), (10, 0), (0, 5)):
            live.ptr(action="move", point=[p[0], p[1], 0], wait_ms=200)
            live.ptr(action="click", point=[p[0], p[1], 0], wait_ms=700)
        time.sleep(0.5)
        live.esc_to_idle()
        gui = count(xsg)
        live.gui(_leave_edit)
        lane.check(ok and gui == mcp and mcp > 1,
                   "BUG-3345: the MCP ellipse carries the internal geometry the Sketcher's Ellipse tool adds",
                   "gui=%s mcp=%s %s" % (gui, mcp, "" if ok else str(v)[:200]))
        ok, v = live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="XSM", geometry="bspline",
                        poles=[[mm(0), mm(20)], [mm(10), mm(30)], [mm(20), mm(20)], [mm(30), mm(30)]])
        extra = _find(v, "internal_geometry") if ok else None
        lane.check(ok and bool(extra), "BUG-3345: a B-spline from poles carries its pole circles and knots",
                   "%s %s" % (extra, "" if ok else str(v)[:200]))
        n = count(xsm)
        ok, v = live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="XSM", geometry="ellipse", center=[mm(40), mm(0)],
                        major_radius=mm(6), minor_radius=mm(3), internal_geometry=False)
        lane.check(ok and count(xsm) == n + 1,
                   "BUG-3345: internal_geometry=false adds the bare curve", str(v)[:200] if not ok else "")

    # ---- BUG-3359..3362: Draft defaults --------------------------------------------------------------------------
    def draft():
        def pref(name):
            return live.gui(lambda d: __import__("draftutils.params", fromlist=["get_param"]).get_param(name))

        ok, v = live.ex("DRAFT.DRAW", kind="arc", points=[[mm(510), mm(0)], [mm(500), mm(10)], [mm(490), mm(0)]],
                        name="XArc")
        face = live.gui(lambda d: [o.MakeFace for o in d.Objects if o.Label == "XArc"])
        lane.check(ok and face == [bool(pref("MakeFaceMode"))],
                   "BUG-3361: the MCP arc's Make Face is the Draft setting the Arc tool uses",
                   "face=%s setting=%s %s" % (face, pref("MakeFaceMode"), "" if ok else str(v)[:200]))
        ok, v = live.ex("DRAFT.DRAW", kind="circle", points=[[mm(560), mm(0)]], radius=mm(3), name="XCirc")
        circ = live.gui(_by_label("XCirc"))
        for action, extra in (("array_ortho", dict(delta=[mm(10), mm(0), mm(0)], count=3)),
                              ("array_polar", dict(count=4, center=[mm(560), mm(20)]))):
            ok, v = live.ex("DRAFT.MODIFY", action=action, objects=[circ], **extra)
            made = _created(v) if ok else []
            link = live.gui(lambda d: [("ExpandArray" in d.getObject(n).PropertiesList) for n in made])
            lane.check(ok and link and link[0] == bool(pref("Draft_array_Link")),
                       "BUG-3359: the MCP %s is a link array exactly when the Draft Link setting is on" % action,
                       "link=%s setting=%s %s" % (link, pref("Draft_array_Link"), "" if ok else str(v)[:200]))
        ok, v = live.ex("DRAFT.DRAW", kind="wire", points=[[mm(600), mm(0)], [mm(660), mm(0)]], name="XPath")
        ok, v = live.ex("DRAFT.MODIFY", action="array_path", objects=[circ], path=live.gui(_by_label("XPath")))
        made = _created(v) if ok else []
        count = live.gui(lambda d: [d.getObject(n).Count for n in made])
        lane.check(ok and count == [4], "BUG-3360: the MCP path array makes 4 copies, as the Path array button",
                   "%s %s" % (count, "" if ok else str(v)[:200]))
        ok, v = live.ex("DRAFT.DRAW", kind="label", points=[[mm(560), mm(0)], [mm(580), mm(20)]], target=circ,
                        label_type="Custom", name="XLabel")
        kind = live.gui(lambda d: [o.LabelType for o in d.Objects if o.Label == "XLabel"])
        lane.check(ok and kind == ["Custom"], "BUG-3362: label_type reaches the label (the Label tool's Custom)",
                   "%s %s" % (kind, "" if ok else str(v)[:200]))

    # ---- BUG-3386: MCP Place after a GUI Place in a second document of the same names ---------------------------
    def place():
        docs = {}
        for tag in ("G", "M"):
            made, err = live.c.tool("document_create", name="X6Place" + tag, pid=os.getpid())
            if err:
                raise RuntimeError("document_create: %s" % made)
            docs[tag] = made
            live.c.tool("session_attach", session_id=made["session_id"])
            live.gui(_activate(made["document"]))
            for n in ("PartA", "PartB"):
                live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=n, length=mm(10), width=mm(10), height=mm(10))
            live.ex("CAD.ASSEMBLY.CREATE", name="AsmP")
            for link, src in (("LA", "PartA"), ("LB", "PartB")):
                live.ex("CAD.ASSEMBLY.INSERT", assembly="AsmP",
                        source={"document": made["document"], "object": src}, name=link)
            ok, v = live.ex("CAD.ASSEMBLY.PLACE", target="LB", position=[mm(37), mm(12), mm(4)])
            lane.check(ok, "place fixture %s built" % tag, str(v)[:200] if not ok else "")

        def base(tag):
            return live.gui(lambda d: [round(c, 3) for c in App.getDocument(docs[tag]["document"])
                                       .getObject("LB").Placement.Base])

        live.c.tool("session_attach", session_id=docs["G"]["session_id"])
        live.gui(_activate(docs["G"]["document"]))
        live.gui(_fit)

        def pick_lb(doc=None):
            import FoamGui
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(docs["G"]["document"], "LB")
            return [o.Name for o in FoamGui.Selection.getSelection()]

        lane.note("place selection %s" % live.gui(pick_lb))
        live.open_tool("FoamCAD_AssemblyPlace", wait_ms=2000)
        time.sleep(1.0)
        typed = live.set_field("position_x", "5")
        pv = live.ptr(action="click", widget="FoamCADAssemblyPlace", item="Preview", wait_ms=2500)
        time.sleep(1.0)
        dn = live.ptr(action="click", widget="FoamCADAssemblyPlace", item="Done", wait_ms=3000)
        time.sleep(1.5)
        gui = base("G")
        panel = live.panel("FoamCADAssemblyPlace")
        lane.note("place: typed=%s preview=%s done=%s fields=%s status=%s" % (
            str(typed)[:200], str(pv)[:150], str(dn)[:150],
            [(f.get("field"), f.get("value")) for f in panel.get("fields") or []][:4],
            [m for m in panel.get("messages") or []][:3]))
        live.esc_to_idle()
        live.c.tool("session_attach", session_id=docs["M"]["session_id"])
        live.gui(_activate(docs["M"]["document"]))
        time.sleep(0.5)
        ok, v = live.ex("CAD.ASSEMBLY.PLACE", target="LB", position=[mm(5), mm(12), mm(4)])
        time.sleep(1.0)
        mcp = base("M")
        lane.check(gui == [5.0, 12.0, 4.0], "BUG-3386: the GUI Place puts LB at (5, 12, 4)", gui)
        lane.check(ok and mcp == gui, "BUG-3386: the MCP Place in the second document of the same names matches",
                   "gui=%s mcp=%s %s" % (gui, mcp, "" if ok else str(v)[:200]))
        live.c.tool("session_attach", session_id=main["session_id"])
        live.gui(_activate(main["document"]))
        for made in docs.values():
            live.gui(lambda d, n=made["document"]: App.closeDocument(n))

    # ---- BUG-3388: Make Drawing with nothing selected once a view exists ----------------------------------------
    def drawing():
        live.gui(_activate(main["document"]))
        for _ in range(2):
            live.esc_to_idle()
            live.gui(_activate(main["document"]))
            live.gui(_clear)
            u = live.undo()
            live.open_tool("FoamCAD_DrawingMake", wait_ms=2500)
            time.sleep(1.0)
            live.commit("Done", wait_ms=6000)
            time.sleep(3.0)
            msgs = _messages(live)
            lane.note("make drawing: undo+%s msgs=%s" % (live.undo() - u, msgs))
        pages = live.gui(lambda d: [o.Name for o in d.Objects if o.TypeId == "TechDraw::DrawPage"])
        lane.check(len(pages) == 2 and not any("select the solids" in (m or "") for m in msgs),
                   "BUG-3388: a second Make Drawing with nothing selected draws the solids (a view already exists)",
                   "pages=%s msgs=%s" % (pages, msgs))

    section("isolation", isolation)
    section("datum", datum)
    section("hole", hole)
    section("move body", move_body)
    section("insert", insert)
    section("sketch", sketch)
    section("draft", draft)
    section("place", place)
    section("drawing", drawing)


L.run(scenario, NAME, timeout=1200)
