# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X5: the Publish tab, driven through the MCP input tools in the live window (run with
Distribution/gui_slot.py; the session record is the result).

W7-R-H-006 Publish Panel shows and hides the Validate and Publish dock and says so; W7-R-H-002 the Exact Geometry,
Tessellation and Manifest buttons write their file into the panel's (pre-filled) folder, and a refusal is said in
the status bar; W7-R-H-003 Validate & Export Package writes the package when the gate passes; W7-R-H-001 Revision
Summary answers in Inspect and the status bar, and session_execute answers QUERY.REVISION_COMPARISON;
W7-R-H-004 CFD Geometry / Export for Solver / IFC Export: Done with no folder refuses with the reason, Done with
one writes; W7-R-H-005 PUB.EXPORT_FOR_SOLVER honours require_fluid_volume=false; W7-R-H-007 IFC Elements takes
the schema spelling IfcWall / IfcWallStandardCase.
"""

import os
import time

import FoamApp as App
import p24_live as L

NAME = "w7x5_publish_p24_gui_check"


def _notices(doc=None):
    from Gui.notices import NOTICES
    return [(n.level, n.text) for n in NOTICES.items]


def _publish_dock(doc=None):
    import FoamGui
    from PySide6 import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADValidatePublish")
    if dock is None:
        return None
    return {"visible": dock.isVisible(), "directory": dock._foamcad_directory.text(),
            "status": dock._foamcad_status.text(), "require": dock._foamcad_options["require_fluid"].isChecked()}


def _require_state(doc=None):
    import FoamGui
    from PySide6 import QtWidgets
    boxes = FoamGui.getMainWindow().findChildren(QtWidgets.QCheckBox, "FoamCADPublishRequireFluid")
    modal = QtWidgets.QApplication.activeModalWidget()
    return {"n": len(boxes), "checked": [b.isChecked() for b in boxes], "enabled": [b.isEnabled() for b in boxes],
            "visible": [b.isVisible() for b in boxes], "modal": modal.objectName() if modal else None}


def _line(name):
    def f(doc=None):
        import FoamGui
        from PySide6 import QtWidgets
        w = FoamGui.getMainWindow().findChild(QtWidgets.QLineEdit, name)
        return w.text() if w is not None else None
    return f


def _wait_file(path, seconds=40.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if os.path.exists(path):
            return True
        time.sleep(0.4)
    return os.path.exists(path)


def scenario(live, lane):
    out = str(live.folder / "out")
    os.makedirs(out, exist_ok=True)

    def section(label, fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - one broken section is a failed check, the rest still run
            lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
        try:
            live.esc_to_idle()
        except Exception:  # noqa: BLE001
            pass

    def said_since(mark, *words):
        """The notices recorded after *mark* (status bar + Notices history) that contain every one of *words*."""
        texts = [t for _lvl, t in (live.gui(_notices) or [])[mark:]]
        return [t for t in texts if all(w.lower() in t.lower() for w in words)], texts

    def wait_said(mark, *words, seconds=40.0):
        end = time.monotonic() + seconds
        while True:
            hits, texts = said_since(mark, *words)
            if hits or time.monotonic() > end:
                return hits, texts
            time.sleep(0.4)

    def type_into(widget, text):
        live.ptr(action="click", widget=widget, wait_ms=300)
        live.keys("Ctrl+A", widget=widget, wait_ms=150)
        if text:
            live.typ(text, widget=widget, wait_ms=300)
        else:
            live.keys("BackSpace", widget=widget, wait_ms=200)

    # ---- fixture: one box, every face in a published wall region; a BIM wall ------------------------------------
    ok, v = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="XPB", length=live.mm(40), width=live.mm(30),
                    height=live.mm(20))
    lane.check(ok, "fixture box", str(v)[:200])
    ok, v = live.ex("SEM.SURFACE.CREATE", name="AllWalls", role="wall",
                    members=["XPB.Face%d" % i for i in range(1, 7)])
    lane.check(ok, "fixture wall region", str(v)[:200])
    rev0 = live.revision()

    # ---- W7-R-H-006: Publish Panel ---------------------------------------------------------------------------
    def panel():
        mark = len(live.gui(_notices))
        live.open_tool("FoamCAD_PublishPanel", wait_ms=2000)
        time.sleep(0.6)
        state = live.gui(_publish_dock)
        lane.check(bool(state and state["visible"]), "W7-R-H-006: Publish Panel shows the Validate and Publish dock",
                   state)
        hits, texts = said_since(mark, "Validate and Publish")
        lane.check(bool(hits), "W7-R-H-006: the status bar says the panel opened", texts[-3:])
        live.open_tool("FoamCAD_PublishPanel", wait_ms=2000)
        time.sleep(0.6)
        state = live.gui(_publish_dock)
        lane.check(bool(state) and not state["visible"], "W7-R-H-006: a second click hides the dock (toggle)", state)
        live.open_tool("FoamCAD_PublishPanel", wait_ms=2000)
        time.sleep(0.6)
        state = live.gui(_publish_dock)
        lane.check(bool(state and state["visible"]), "W7-R-H-006: a third click shows it again", state)
        lane.check(bool(state and state["directory"].strip()),
                   "W7-R-H-002: the package directory is pre-filled", state)

    # ---- W7-R-H-002: single files ------------------------------------------------------------------------------
    def singles():
        state = live.gui(_publish_dock)
        if not (state and state["require"]):  # the default: a fluid volume is required
            live.ptr(action="click", widget="FoamCADPublishRequireFluid", point=[8, 8], wait_ms=500)
        folder = os.path.join(out, "single")
        type_into("FoamCADPublishDirectory", folder)
        lane.check(live.gui(_publish_dock)["directory"] == folder, "typed package directory",
                   live.gui(_publish_dock))
        mark, u = len(live.gui(_notices)), live.undo()
        live.open_tool("FoamCAD_GenerateExact", wait_ms=2000)
        hits, texts = wait_said(mark, "refused")
        lane.check(bool(hits), "W7-R-H-002: Exact Geometry refused by the gate says so in the status bar", texts[-3:])
        lane.check(not os.path.exists(os.path.join(folder, "geometry.step")), "a refused generator writes nothing")
        lane.check(live.undo() == u, "a refused generator adds no undo step", "undo %s -> %s" % (u, live.undo()))
        live.ptr(action="click", widget="FoamCADPublishRequireFluid", point=[8, 8], wait_ms=500)
        lane.check(live.gui(_publish_dock)["require"] is False, "Require a published fluid volume unticked",
                   live.gui(_publish_dock))
        for action, name in (("FoamCAD_GenerateExact", "geometry.step"),
                             ("FoamCAD_GenerateTessellation", "geometry.stl"),
                             ("FoamCAD_GenerateManifest", "manifest.json")):
            mark = len(live.gui(_notices))
            live.open_tool(action, wait_ms=2000)
            wrote = _wait_file(os.path.join(folder, name))
            lane.check(wrote, "W7-R-H-002: %s writes %s" % (action, name), sorted(os.listdir(folder))
                       if os.path.isdir(folder) else "no folder")
            hits, texts = wait_said(mark, name.split(".")[0])
            lane.check(bool(hits), "W7-R-H-002: %s names what it wrote in the status bar" % action, texts[-3:])

    # ---- W7-R-H-003: Validate & Export Package -------------------------------------------------------------------
    def package():
        folder = os.path.join(out, "package")
        type_into("FoamCADPublishDirectory", folder)
        mark = len(live.gui(_notices))
        live.open_tool("FoamCAD_PublishPackage", wait_ms=2500)
        wrote = _wait_file(os.path.join(folder, "package.json"))
        lane.check(wrote, "W7-R-H-003: Validate & Export Package writes the package when the gate passes",
                   sorted(os.listdir(folder)) if os.path.isdir(folder) else "no folder")
        hits, texts = wait_said(mark, "package")
        lane.check(bool(hits), "W7-R-H-003: the status bar says the package was written", texts[-4:])
        # the gate refusing: fluid volume required again, a fresh folder
        # On the box itself: a long status line widens the dock, and the centre of the stretched check box row
        # then lies beyond its text, where a click does not toggle it (Qt's QCheckBox hit area).
        live.ptr(action="click", widget="FoamCADPublishRequireFluid", point=[8, 8], wait_ms=600)
        lane.check(live.gui(_publish_dock)["require"] is True, "Require a published fluid volume ticked again",
                   live.gui(_require_state))
        refused = os.path.join(out, "package_refused")
        type_into("FoamCADPublishDirectory", refused)
        mark = len(live.gui(_notices))
        live.open_tool("FoamCAD_PublishPackage", wait_ms=2500)
        hits, texts = wait_said(mark, "fluid volume")
        lane.check(bool(hits), "W7-R-H-003: a refused gate names the reason in the status bar", texts[-3:])
        lane.check(not os.path.exists(os.path.join(refused, "manifest.json")), "a refused package writes nothing")

    # ---- W7-R-H-001: Revision Summary ----------------------------------------------------------------------------
    def revision():
        mark = len(live.gui(_notices))
        live.open_tool("FoamCAD_QueryRevisionComparison", wait_ms=2500)
        time.sleep(0.8)
        docks = [d.get("objectName") for d in live.ui().get("docks") or []]
        lane.check("FoamCADInspect" in docks,
                   "W7-R-H-001: Revision Summary opens Inspect", docks)
        hits, texts = wait_said(mark, "Revision Summary")
        lane.check(bool(hits), "W7-R-H-001: the status bar names the Revision Summary answer", texts[-3:])
        v, err = live.c.tool("session_execute", operation_id="QUERY.REVISION_COMPARISON",
                             expected_revision=live.revision(), params={"left": rev0, "right": live.revision()})
        lane.check(not err and isinstance(v, dict) and str(v.get("status", "")).upper() == "ANSWERED",
                   "W7-R-H-001: session_execute answers QUERY.REVISION_COMPARISON", str(v)[:300])
        v, err = live.c.tool("session_execute", operation_id="QUERY.REVISION_COMPARISON",
                             expected_revision=live.revision(), params={"left": "nope", "right": "nope"})
        lane.check(bool(err) and isinstance(v, dict) and "semantic ID" in str(v),
                   "W7-R-H-001: a bad revision is refused with the reason", str(v)[:300])

    def closes_as_owner_ruled(label, command):
        """OD-1 (owner 2026-12-19): a panel opened by a single click closes with its Done; one Esc closes an open one."""
        still = live.wait_closed()  # the file is there before the job that wrote it has ended
        lane.check(still is None, "%s: opened by a single click, the panel closes with its Done (OD-1)" % label, still)
        live.open_tool(command, wait_ms=2500)
        presses = live.esc_to_idle()
        lane.check(presses == 1, "%s: one Esc closes the panel" % label, presses)

    # ---- W7-R-H-004: the three export panels ---------------------------------------------------------------------
    def cfd():
        live.open_tool("FoamCAD_PublishCfdGeometry", wait_ms=2000)
        time.sleep(0.8)
        lane.check(bool((live.gui(_line("FoamCADCfdGeometryFolder")) or "").strip()),
                   "W7-R-H-004: CFD Geometry pre-fills its output folder", live.gui(_line("FoamCADCfdGeometryFolder")))
        type_into("FoamCADCfdGeometryFolder", "")
        mark = len(live.gui(_notices))
        live.commit("Done", wait_ms=2500)
        hits, texts = wait_said(mark, "folder", seconds=10)
        lane.check(bool(hits), "W7-R-H-004: CFD Geometry Done with no folder says why", texts[-3:])
        folder = os.path.join(out, "cfd")
        type_into("FoamCADCfdGeometryFolder", folder)
        live.tick("require_fluid_volume", False, group="Advanced")
        mark = len(live.gui(_notices))
        live.commit("Done", wait_ms=3000)
        lane.check(_wait_file(os.path.join(folder, "cfd_geometry.json")),
                   "W7-R-H-004: CFD Geometry Done writes the set",
                   sorted(os.listdir(folder)) if os.path.isdir(folder) else wait_said(mark, "")[1][-3:])
        closes_as_owner_ruled("CFD Geometry", "FoamCAD_PublishCfdGeometry")

    def solver():
        live.open_tool("FoamCAD_ExportForSolver", wait_ms=2000)
        time.sleep(0.8)
        f = live.field("folder") or {}
        lane.check(bool(str(f.get("value") or "").strip()), "Export for Solver pre-fills its folder", f)
        folder = os.path.join(out, "solver")
        live.set_field("folder", folder)
        mark = len(live.gui(_notices))
        live.commit("Done", wait_ms=3000)
        hits, texts = wait_said(mark, "fluid volume")
        lane.check(bool(hits), "W7-R-H-004: Export for Solver refused by the gate says why", texts[-3:])
        live.tick("require_fluid_volume", False)
        live.commit("Done", wait_ms=3000)
        lane.check(_wait_file(os.path.join(folder, "export_for_solver.json")),
                   "W7-R-H-004: Export for Solver Done writes the export (fluid volume not required)",
                   sorted(os.listdir(folder)) if os.path.isdir(folder) else "no folder")
        closes_as_owner_ruled("Export for Solver", "FoamCAD_ExportForSolver")
        ok, v = live.ex("PUB.EXPORT_FOR_SOLVER", output_dir=os.path.join(out, "solver_mcp"),
                        require_fluid_volume=False)
        lane.check(ok, "W7-R-H-005: PUB.EXPORT_FOR_SOLVER honours require_fluid_volume=false", str(v)[:300])

    def ifc():
        live.open_tool("FoamCAD_PublishIfc", wait_ms=2500)
        time.sleep(1.0)
        lane.check(bool((live.gui(_line("FoamCADIfcPath")) or "").strip()), "W7-R-H-004: IFC Export pre-fills its file",
                   live.gui(_line("FoamCADIfcPath")))
        type_into("FoamCADIfcPath", "")
        mark = len(live.gui(_notices))
        live.commit("Done", wait_ms=2500)
        hits, texts = wait_said(mark, ".ifc", seconds=10)
        lane.check(bool(hits), "W7-R-H-004: IFC Export Done with no file says why", texts[-3:])
        path = os.path.join(out, "x5.ifc")
        type_into("FoamCADIfcPath", path)
        live.commit("Done", wait_ms=3000)
        lane.check(_wait_file(path), "W7-R-H-004: IFC Export Done writes the file", path)
        closes_as_owner_ruled("IFC Export", "FoamCAD_PublishIfc")

    # ---- W7-R-H-007: IFC Elements, schema spelling -----------------------------------------------------------------
    def ifc_elements():
        ok, v = live.ex("CAD.BIM.WALL", start=[live.mm(0)] * 3, end=[live.mm(3000), live.mm(0), live.mm(0)],
                        label="XW1")
        lane.check(ok, "fixture BIM wall", str(v)[:200])
        wall = live.gui(lambda doc: next((o.Name for o in doc.Objects if o.Label == "XW1"), "XW1"))
        for spelling, stored in (("IfcWallStandardCase", "Wall Standard Case"), ("IfcWall", "Wall")):
            ok, v = live.ex("CAD.BIM.IFC_ELEMENTS", elements={"object": wall, "ifc_type": spelling})
            got = live.gui(lambda doc: getattr(doc.getObject(wall), "IfcType", None))
            lane.check(ok and got == stored, "W7-R-H-007: IFC Elements takes %s (stored %r)" % (spelling, stored),
                       "%s; IfcType=%r" % (str(v)[:200], got))
        ok, v = live.ex("CAD.BIM.IFC_ELEMENTS", elements={"object": wall, "ifc_type": "IfcNoSuchThing"})
        lane.check(not ok and "accepts" in str(v), "W7-R-H-007: an unknown class is refused with the reason",
                   str(v)[:300])

    section("publish panel", panel)
    section("single files", singles)
    section("package", package)
    section("revision summary", revision)
    section("cfd geometry", cfd)
    section("export for solver", solver)
    section("ifc export", ifc)
    section("ifc elements", ifc_elements)


L.run(scenario, NAME, timeout=900)
