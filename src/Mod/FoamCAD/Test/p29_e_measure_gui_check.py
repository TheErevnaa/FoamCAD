# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 lane E, P29-199 (live GUI): Measure reads a disc's and a torus's diameter, the angle of two cylinder
axes and a body's inertia about a picked edge, in its Reading block, and MCP CAD.MEASURE reports the same pair numbers.

* disc: Cyl.Face2 (the top of a 5 mm cylinder) shows Radius 5 and Diameter 10 (before: area only).
* torus: Tor.Face1 shows Radius 5 (tube), Diameter 10 and Major radius 30.
* axes: Cyl.Face1 + Tilt.Face1 (axes Z and X+Z) show Angle 45 deg and no Plane to plane row.
* inertia: BoxA (40 mm cube at the origin, no material) + Axis.Edge1 (the Z axis) show Inertia about line
  68266666.67 mm^5; MCP CAD.MEASURE entities=[BoxA, Axis.Edge1] reports inertia_about_line_mm5 equal to it.
* the panel is read-only: no undo step; Esc closes it.
Run: python Distribution/gui_evidence.py --script Test/p29_e_measure_gui_check.py
"""
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def reading(live):
    """{row label: value text} of the Measure panel's Reading block."""
    def read(_doc):
        import FoamGui
        from PySide import QtWidgets
        box = FoamGui.getMainWindow().findChild(QtWidgets.QGroupBox, "FoamCADMeasureReading")
        if box is None:
            return None
        return {w.objectName()[len("FoamCADMeasureValue_"):]: w.text()
                for w in box.findChildren(QtWidgets.QLabel) if w.objectName().startswith("FoamCADMeasureValue_")}
    return live.gui(read)


def settle(live, want, limit=10.0):
    end = time.time() + limit
    rows = reading(live) or {}
    while time.time() < end and not all(k in rows for k in want):
        live.ui()
        rows = reading(live) or {}
    return rows


def first_number(text):
    try:
        return float(str(text).split()[0])
    except (IndexError, ValueError):
        return None


def scenario(live, lane):
    live.feature("Cyl", lambda Part, V: Part.makeCylinder(5, 20, V(100, 0, 0)))
    live.feature("Tilt", lambda Part, V: Part.makeCylinder(3, 10, V(140, 0, 0), V(1, 0, 1)))
    live.feature("Tor", lambda Part, V: Part.makeTorus(30, 5, V(0, 120, 0)))
    live.feature("BoxA", lambda Part, V: Part.makeBox(40, 40, 40))
    live.feature("Axis", lambda Part, V: Part.makeLine(V(0, 0, 0), V(0, 0, 10)))
    live.esc_to_idle()
    undo0 = live.undo() or 0
    live.select()
    out, err = live.open_tool("FoamCAD_Measure")
    lane.check(not err and reading(live) is not None, "P29-199 the Measure panel opens with its Reading block",
               str(out)[:200])

    live.select("Cyl.Face2")
    rows = settle(live, ("Radius", "Diameter"))
    lane.check(first_number(rows.get("Radius")) == 5.0 and first_number(rows.get("Diameter")) == 10.0,
               "P29-199 disc: the cylinder's top face reads Radius 5 and Diameter 10", rows)

    live.select("Tor.Face1")
    rows = settle(live, ("Majorradius",))
    lane.check(first_number(rows.get("Radius")) == 5.0 and first_number(rows.get("Diameter")) == 10.0
               and first_number(rows.get("Majorradius")) == 30.0,
               "P29-199 torus: Radius 5, Diameter 10, Major radius 30", rows)

    live.select("Cyl.Face1", "Tilt.Face1")
    rows = settle(live, ("Angle",))
    lane.check(rows.get("Angle", "").startswith("45") and "Planetoplane" not in rows,
               "P29-199 axes: two cylinders read the 45 deg angle of their axes, no plane-to-plane row", rows)

    live.select("BoxA", "Axis.Edge1")
    rows = settle(live, ("Inertiaaboutline",))
    expected = 64000.0 * 3200.0 / 12.0 + 64000.0 * 800.0
    shown = first_number(rows.get("Inertiaaboutline"))
    lane.check(shown is not None and math.isclose(shown, expected, rel_tol=1e-6)
               and rows.get("Inertiaaboutline", "").endswith("mm⁵"),
               "P29-199 inertia: BoxA about Axis.Edge1 reads %.2f mm^5 (no material)" % expected, rows)

    lane.check((live.undo() or 0) == undo0, "P29-199 reading adds no undo step (%s -> %s)" % (undo0, live.undo()))
    esc = live.esc_to_idle()
    lane.check(esc is not None and reading(live) is None, "P29-199 Esc closes Measure", esc)

    ok, v = live.ex("CAD.MEASURE", entities=["BoxA", "Axis.Edge1"], quantities=["distance"])
    payload = next((a.get("payload") for a in (v or {}).get("artifacts") or []
                    if isinstance(a.get("payload"), dict) and "inertia_about_line_mm5" in a.get("payload")), {})
    lane.check(ok and math.isclose(payload.get("inertia_about_line_mm5", 0.0), expected, rel_tol=1e-6),
               "P29-199 MCP CAD.MEASURE reports inertia_about_line_mm5 = the panel's value", str(v)[:300])
    ok, v = live.ex("CAD.MEASURE", entities=["Cyl.Face1", "Tilt.Face1"], quantities=["distance"])
    payload = next((a.get("payload") for a in (v or {}).get("artifacts") or []
                    if isinstance(a.get("payload"), dict) and "axis_angle_deg" in a.get("payload")), {})
    lane.check(ok and math.isclose(payload.get("axis_angle_deg", 0.0), 45.0, abs_tol=1e-6),
               "P29-199 MCP CAD.MEASURE reports axis_angle_deg 45 for the two cylinders", str(v)[:300])


L.run(scenario, "p29_e_measure_gui_check")
