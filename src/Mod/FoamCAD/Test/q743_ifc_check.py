# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-743 native check: PUB.IFC_EXPORT openings, fillings, per-face colours, door/window classes,
layered/profiled materials and textures on real FreeCAD solids, re-read with ifcopenshell.

Run:  foamcadcmd src/Mod/FoamCAD/Test/q743_ifc_check.py   (judged by [PASS]/[FAIL] lines)
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import q21_ifc_check as Q  # noqa: E402
from foamcad.publish import ifc_inspect  # noqa: E402

import ifcopenshell  # noqa: E402
import ifcopenshell.util.element as ue  # noqa: E402


def main():
    check = Q.check
    doc = FoamApp.newDocument("q743")

    def box(label, l, w, h, at):
        o = doc.addObject("Part::Box", label)
        o.Length, o.Width, o.Height = l, w, h
        o.Placement = FoamApp.Placement(FoamApp.Vector(*at), FoamApp.Rotation())
        return o

    box("Wall", 4000.0, 200.0, 2700.0, (0.0, 0.0, 0.0))
    box("DoorCutter", 900.0, 300.0, 2100.0, (1000.0, -50.0, 0.0))
    box("Door", 900.0, 60.0, 2100.0, (1000.0, 70.0, 0.0))
    box("Window", 800.0, 60.0, 1000.0, (2500.0, 70.0, 900.0))
    box("Panel", 1000.0, 100.0, 1000.0, (6000.0, 0.0, 0.0))
    base = box("HoleBase", 2000.0, 200.0, 2000.0, (0.0, 5000.0, 0.0))
    cutter2 = box("HoleCutter", 400.0, 300.0, 400.0, (800.0, 4950.0, 800.0))
    cut = doc.addObject("Part::Cut", "HoleHost")
    cut.Base, cut.Tool = base, cutter2
    ghost = doc.addObject("Part::Feature", "Ghost")
    ghost.addProperty("App::PropertyString", "IfcGlobalId", "IFC", "id")
    ghost.IfcGlobalId = "3Ghost000000000000000A"
    ghost.addProperty("App::PropertyString", "IfcAttributes", "IFC", "attrs")
    ghost.IfcAttributes = json.dumps({"name": "Ghost", "psets": {"Pset_G": {"Mark": "G"}}})
    doc.recompute()
    run = Q.session(doc)
    assign = {
        "Wall": {"class": "IfcWall", "storey": "G",
                 "openings": [{"object": "DoorCutter", "name": "Door void", "filling": "Door"}],
                 "layers": [{"material": "Brick", "thickness": 100.0}, {"material": "Plaster", "thickness": 100.0}],
                 "texture": {"url": "tex/brick.png", "scale": 500.0}},
        "Door": {"class": "door", "storey": "G"},
        "Window": {"class": "window", "storey": "G", "profile": {"material": "Alu", "x": 60.0, "y": 40.0}},
        "HoleHost": {"class": "IfcWall", "storey": "G", "openings": [{"object": "HoleCutter", "name": "Hole"}]},
        "Ghost": {"storey": "G"},
        "Panel": {"class": "IfcPlate", "storey": "G",
                  "face_colours": [[1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 0], [0, 1, 1], [1, 0, 1]]},
    }
    tmp = tempfile.mkdtemp(prefix="foamcad_q743_")
    try:
        path = str(Path(tmp) / "m.ifc")
        res = run("PUB.IFC_EXPORT", path=path, assignments=assign, storey_elevations={"G": Q.mm(0.0)},
                  deviation_mm=Q.mm(0.5))
        check(res.status is Q.LifecycleState.COMMITTED, f"committed ({res.status}) {getattr(res, 'message', '')}")
        f = ifcopenshell.open(path)
        voids = f.by_type("IfcRelVoidsElement")
        wall_voids = [v for v in voids if v.RelatingBuildingElement.Name == "Wall"]
        check(len(wall_voids) == 1 and wall_voids[0].RelatedOpeningElement.Name == "Door void",
              "one void in Wall named 'Door void'")
        fills = f.by_type("IfcRelFillsElement")
        check(len(fills) == 1 and fills[0].RelatedBuildingElement.is_a("IfcDoor"), "the void is filled by the IfcDoor")
        check(len(f.by_type("IfcWindow")) == 1, "IfcWindow written")
        wall = next(w for w in f.by_type("IfcWall"))
        mat = ue.get_material(wall)
        check(mat is not None and mat.is_a("IfcMaterialLayerSetUsage")
              and [l.Material.Name for l in mat.ForLayerSet.MaterialLayers] == ["Brick", "Plaster"], "layered material")
        prof = ue.get_material(f.by_type("IfcWindow")[0])
        check(prof is not None and prof.is_a("IfcMaterialProfileSet"), "profiled material on the window")
        check(len(f.by_type("IfcIndexedTriangleTextureMap")) == 1, "texture map on the wall")
        cm = f.by_type("IfcIndexedColourMap")
        check(len(cm) == 1 and len(cm[0].Colours.ColourList) == 6, "six per-face colours on the plate")
        check(len(f.by_type("IfcBuildingElementProxy")) == 1, "the cutter solids are voids, not separate proxies "
              f"({[p.Name for p in f.by_type('IfcBuildingElementProxy')]})")
        hole_host = next(w for w in f.by_type("IfcWall") if w.Name == "HoleHost")
        hv = ifc_inspect.inspect_ifc(Path(path).read_text(encoding="utf-8"))["elements"][hole_host.GlobalId]
        check(abs(hv["volume_mm3"] - 2000.0 * 200.0 * 2000.0) < 1.0, f"host written uncut: volume {hv['volume_mm3']}")
        check(len(f.by_type("IfcRelVoidsElement")) == 2, "two voids: door and hole")
        gh = [p for p in f.by_type("IfcBuildingElementProxy")]
        check(len(gh) == 1 and gh[0].Representation is None, "body-less Ghost written without a representation")
        read = ifc_inspect.inspect_ifc(Path(path).read_text(encoding="utf-8"))
        check(read["problems"] == [], f"independent reader: no problems {read['problems']}")
    finally:
        FoamApp.closeDocument(doc.Name)
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"Q743: {Q._passes[0]} pass / {len(Q._failures)} fail")
    return 1 if Q._failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
