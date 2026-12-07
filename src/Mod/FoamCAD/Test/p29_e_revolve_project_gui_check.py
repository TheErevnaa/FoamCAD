# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 lane E, P29-175 (live GUI): the Revolve tool's "Project axis onto profile" option (Advanced group).

* a 10 x 10 sketch on the XZ plane at x 40..50 is selected and Revolve opened: the panel has the Project axis
  box in Advanced, off by default (R7);
* Axis Z through the Axis point (30, 5, 0) lies off the profile plane (y = 0); with the box ticked, Done commits
  one undo step and the Revolution has ProjectAxis True, Base.y 0 and the torus volume 2 pi 15 100;
* Esc on a second open cancels with no undo step;
* MCP CAD.REVOLVE project_axis=True is accepted and sets ProjectAxis.
Needs the lead's param_spec_p29e merge (NOTES.md hunk H1) and the P29-175 C++ build.
Run: python Distribution/gui_evidence.py --script Test/p29_e_revolve_project_gui_check.py
"""
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

TORUS = 2 * math.pi * 15.0 * 100.0


def rect(live, name):
    mm = live.mm
    live.ex("CAD.SKETCH.CREATE", name=name, plane="XZ", position=[mm(0), mm(0), mm(0)])
    corners = [(40, 0), (50, 0), (50, 10), (40, 10)]
    for a, b in zip(corners, corners[1:] + corners[:1]):
        live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=(mm(a[0]), mm(a[1])),
                end=(mm(b[0]), mm(b[1])))


def axis_z_through(x, y, z):
    def put(_doc):
        from PySide6 import QtWidgets
        import FoamGui
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        fields = dock._foamcad_fields
        fields["axis"][0].setCurrentText("Z")
        for spin, value in zip(fields["axis_point"][0]._foamcad_parts, (x, y, z)):
            spin.setValue(value)
        return fields["axis"][0].currentText()
    return put


def revolution(_doc):
    obj = next((o for o in reversed(_doc.Objects) if o.TypeId == "PartDesign::Revolution"), None)
    if obj is None:
        return None
    body = obj.getParentGeoFeatureGroup()
    return {"name": obj.Name, "project": bool(getattr(obj, "ProjectAxis", False)), "base_y": obj.Base.y,
            "volume": body.Shape.Volume if body is not None and body.Shape.Solids else None}


def scenario(live, lane):
    rect(live, "Prof")
    live.esc_to_idle()
    live.select("Prof")
    live.open_tool("FoamCAD_Revolve")
    field = live.field("project_axis")
    lane.check(field is not None and not field.get("value"),
               "P29-175 the Revolve panel has Project axis onto profile, off by default", str(field)[:200])
    lane.check(live.gui(axis_z_through(30.0, 5.0, 0.0)) == "Z", "P29-175 Axis Z through (30, 5, 0), off the plane")
    lane.check(live.tick("project_axis", True, group="Advanced"), "P29-175 the Project axis box ticks")
    undo0 = live.undo() or 0
    result = live.done(undo0)
    lane.check(result["undo"] == undo0 + 1 and result["undo_esc"] == result["undo"],
               "P29-175 Done commits one undo step; Esc adds none", result)
    rev = live.gui(revolution) or {}
    lane.check(rev.get("project") and abs(rev.get("base_y", 9.0)) < 1e-6
               and rev.get("volume") is not None and abs(rev["volume"] - TORUS) <= 1e-6 * TORUS,
               "P29-175 the axis is projected onto the profile plane: Base.y 0, torus volume", rev)

    rect(live, "Prof2")
    live.esc_to_idle()
    live.select("Prof2")
    undo1 = live.undo() or 0
    live.open_tool("FoamCAD_Revolve")
    time.sleep(0.5)
    esc = live.esc_to_idle()
    lane.check(esc is not None and (live.undo() or 0) == undo1, "P29-175 Esc cancels Revolve with no step", esc)

    mm = live.mm
    ok, v = live.ex("CAD.REVOLVE", profile="Prof2", axis="Z", axis_base=[mm(30), mm(5), mm(0)], body=True,
                    project_axis=True, name="RevMcp")
    rev = live.gui(revolution) or {}
    lane.check(ok and rev.get("project"), "P29-175 MCP CAD.REVOLVE project_axis=True sets ProjectAxis",
               str(v)[:300])


L.run(scenario, "p29_e_revolve_project_gui_check")
