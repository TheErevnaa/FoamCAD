# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-026 wave 6.4: each solid-making operation gives the same solid in the XY, XZ and YZ orientations.

One L-shaped profile is sketched on XY, XZ and YZ (the same sketch coordinates each time) and run through extrude
(CAD.PAD), revolve (CAD.REVOLVE about the sketch's vertical axis), loft (CAD.LOFT to a smaller copy 20 along the
normal), sweep (CAD.SWEEP along a line and an R30 bend in the plane through the profile's x axis and its normal),
shell (CAD.SHELL, closed, 1.5 inward), fillet (CAD.FILLET R2 on the edges along the normal), pull
(DIRECT.PULL.PLANAR of the far cap face, +5) and combine (DIRECT.COMBINE.MERGE with a shifted copy). The three
results of each operation must be valid and match in volume and area to 1e-6 relative (``_replay_grade``).

Small and quick: about 30 facade commands per orientation on one 30 x 20 profile.

FoamCADCmd runs this file as a module named after it, so the check runs at import.
Run:  FoamCADCmd Test/w6_orientation_invariance_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _model_replay as replay  # noqa: E402  (swaps in this tree's foamcad first)
import FoamApp  # noqa: E402

from _replay_grade import compare_orientations  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402

PROFILE = [(5, -6), (25, -6), (25, 0), (11, 0), (11, 8), (5, 8)]  # an L clear of the sketch's vertical axis
SMALL = [(8, -3), (20, -3), (20, 0), (12, 0), (12, 5), (8, 5)]
SHIFT = (8, 4)
# orientation -> (profile plane, extrude normal axis, path plane, (u, n) -> path-sketch point)
ORIENTATIONS = {
    "XY": ("XY", "z", "XZ", lambda u, n: (u, n)),
    "XZ": ("XZ", "y", "XY", lambda u, n: (u, -n)),
    "YZ": ("YZ", "x", "XY", lambda u, n: (n, u)),
}
OPERATIONS = ("extrude", "revolve", "loft", "sweep", "shell", "fillet", "pull", "combine")
passed = failed = 0


def check(ok, text):
    global passed, failed
    passed += int(bool(ok))
    failed += int(not ok)
    print("[%s] %s" % ("PASS" if ok else "FAIL", text), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


class Run:
    def __init__(self, orient):
        self.orient = orient
        self.plane, self.axis, self.path_plane, self.to_path = ORIENTATIONS[orient]
        self.doc, self.facade = replay.new_facade("W6Orient" + orient)
        self.refused = {}

    def run(self, label, operation, **params):
        result = replay.execute(self.facade, operation, params)
        if not getattr(result, "succeeded", False):
            self.refused[label] = "%s %s: %s" % (operation, result.status.value, (result.message or "")[:200])
            return None
        shapes = [self.doc.getObject(r.identifier) for r in result.created]
        shapes = [o for o in shapes if o is not None and getattr(o, "Shape", None) is not None and o.Shape.Solids]
        return shapes[-1].Name if shapes else (params.get("name") or params.get("base"))

    def sketch(self, name, points, plane=None, offset=None):
        params = {"name": name, "plane": plane or self.plane, "position": [mm(0)] * 3}
        if offset is not None:
            params["offset"] = mm(offset)
        self.run(name, "CAD.SKETCH.CREATE", **params)
        for i, (a, b) in enumerate(zip(points, points[1:] + points[:1])):
            self.run(name, "CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=(mm(a[0]), mm(a[1])),
                     end=(mm(b[0]), mm(b[1])))
        return name

    def measure(self, name):
        obj = self.doc.getObject(name) if name else None
        return replay.measure(obj) if obj is not None else None

    def far_cap(self, name):
        """1-based number of the pad's far planar cap (normal along the extrude axis, farthest out)."""
        shape = self.doc.getObject(name).Shape
        k = "xyz".index(self.axis)
        best = None
        for i, face in enumerate(shape.Faces, 1):
            if type(face.Surface).__name__ != "Plane":
                continue
            normal = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
            if abs(abs(normal[k]) - 1) > 1e-9:
                continue
            reach = abs(face.CenterOfMass[k])
            if best is None or reach > best[0]:
                best = (reach, i)
        return best[1]

    def pad(self, name, points=PROFILE):
        return self.run(name, "CAD.PAD", profile=self.sketch(name + "Sketch", points), length=mm(15), name=name)

    def build(self):
        """{operation: measured result}, each measured as soon as it is made, on a pad of its own."""
        out = {"extrude": self.measure(self.pad("Pad"))}
        out["revolve"] = self.measure(self.run("revolve", "CAD.REVOLVE", profile=self.sketch("RevProfile", PROFILE),
                                               axis="V_Axis", angle=Quantity(270.0, "deg"), name="Rev"))
        top = self.sketch("LoftTop", SMALL, offset=20)
        out["loft"] = self.measure(self.run("loft", "CAD.LOFT", sections=[self.sketch("LoftBase", PROFILE), top],
                                            solid=True, name="Loft"))
        path = "SweepPath"
        self.run(path, "CAD.SKETCH.CREATE", name=path, plane=self.path_plane, position=[mm(0)] * 3)
        a, b = self.to_path(15, 0), self.to_path(15, 20)
        self.run(path, "CAD.SKETCH.GEOMETRY.CREATE", sketch=path, geometry="line", start=(mm(a[0]), mm(a[1])),
                 end=(mm(b[0]), mm(b[1])))
        centre = self.to_path(45, 20)
        p1, p2 = self.to_path(15, 20), self.to_path(45 - 30 * 0.5 ** 0.5, 20 + 30 * 0.5 ** 0.5)
        a1, a2 = (math.degrees(math.atan2(p[1] - centre[1], p[0] - centre[0])) for p in (p1, p2))
        if (a2 - a1) % 360 > 180:  # the sketch draws an arc counter-clockwise from start to end: take the 45 deg one
            a1, a2 = a2, a1
        self.run(path, "CAD.SKETCH.GEOMETRY.CREATE", sketch=path, geometry="arc", center=(mm(centre[0]), mm(centre[1])),
                 radius=mm(30), start_angle=Quantity(a1, "deg"), end_angle=Quantity(a2, "deg"))
        out["sweep"] = self.measure(self.run("sweep", "CAD.SWEEP", profile=self.sketch("SweepProfile", PROFILE),
                                             path=path, solid=True, frenet=True, name="Sweep"))
        base = self.pad("ShellBase")
        out["shell"] = base and self.measure(self.run("shell", "CAD.SHELL", base=base, thickness=mm(1.5),
                                                      name="Shelled"))
        base = self.pad("FilletBase")
        out["fillet"] = base and self.measure(self.run(
            "fillet", "CAD.FILLET", base=base, radius=mm(2), name="Filleted",
            select={"direction": self.axis, "convexity": "convex", "count": "all"}))
        base = self.pad("PullBase")
        out["pull"] = base and self.measure(self.run("pull", "DIRECT.PULL.PLANAR", base=base,
                                                     faces=[self.far_cap(base)], distance=mm(5), name="Pulled"))
        base, tool = self.pad("MergeBase"), self.pad("MergeTool", [(x + SHIFT[0], y + SHIFT[1]) for x, y in PROFILE])
        out["combine"] = base and tool and self.measure(self.run("combine", "DIRECT.COMBINE.MERGE", base=base,
                                                                 tools=[tool], name="Merged"))
        return {op: out.get(op) or None for op in OPERATIONS}

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


try:
    results, refused = {}, {}
    for orient in ORIENTATIONS:
        run = Run(orient)
        try:
            results[orient] = run.build()
            refused[orient] = run.refused
        finally:
            run.close()
    for orient, items in refused.items():
        for label, message in items.items():
            print("  %s %s refused: %s" % (orient, label, message), flush=True)
    for op in OPERATIONS:
        for ok, text in compare_orientations(op, {o: results[o][op] for o in ORIENTATIONS}):
            check(ok, text)
except Exception:  # noqa: BLE001 - reported as a failure
    import traceback

    traceback.print_exc()
    check(False, "the check ran to the end")
print("W6 ORIENTATION INVARIANCE: %d pass, %d fail" % (passed, failed), flush=True)
