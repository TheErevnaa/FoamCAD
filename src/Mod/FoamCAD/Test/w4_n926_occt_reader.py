# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 N9-26: read a STEP file in a SEPARATE FoamCADCmd process and write what is in it as JSON.

Not the exporting code path: no foamcad import, no step_compare, no FoamCAD document. Used by the exchange journey as
the OCCT-side independent reader (geometry via ``Part.read``, structure via ``Import.insert``).

Environment: FOAMCAD_W4_READ = STEP path, FOAMCAD_W4_OUT = JSON path. (foamcadcmd runs a file as a module named after
the file, not ``__main__``, so the work is at module level.)
"""
import json
import os
import traceback

import FoamApp
import Part

_path = os.environ["FOAMCAD_W4_READ"]
_out = os.environ["FOAMCAD_W4_OUT"]
_result = {"path": _path}
try:
    shape = Part.read(_path)
    _result["valid"] = bool(shape.isValid())
    solids = []
    for s in shape.Solids:
        bb = s.BoundBox
        com = s.CenterOfMass
        solids.append({"volume": s.Volume, "area": s.Area, "valid": bool(s.isValid()),
                       "com": [com.x, com.y, com.z], "bbox": [bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax]})
    solids.sort(key=lambda r: (round(r["volume"], 3), r["com"]))
    _result["solids"] = solids
    _result["shells_free"] = len(shape.Shells) - sum(len(s.Shells) for s in shape.Solids)
    _result["total_volume"] = sum(r["volume"] for r in solids)
    _result["total_area"] = sum(r["area"] for r in solids)
except Exception as exc:  # recorded, never swallowed: the journey fails on it
    _result["part_read_error"] = "%s: %s" % (type(exc).__name__, exc)
    _result["trace"] = traceback.format_exc()[-600:]

try:
    import Import
    doc = FoamApp.newDocument("W4Read")
    Import.insert(_path, doc.Name)
    doc.recompute()
    _result["xde_objects"] = sorted((o.TypeId, o.Label) for o in doc.Objects)
    _result["xde_parts"] = sorted(o.Label for o in doc.Objects if o.TypeId == "App::Part")
    _result["xde_links"] = sorted(o.Label for o in doc.Objects if o.TypeId == "App::Link")
    _result["xde_shapes"] = sorted(o.Label for o in doc.Objects if hasattr(o, "Shape") and o.TypeId.startswith("Part::"))
    FoamApp.closeDocument(doc.Name)
except Exception as exc:
    _result["xde_error"] = "%s: %s" % (type(exc).__name__, exc)

with open(_out, "w", encoding="utf-8") as handle:
    json.dump(_result, handle, sort_keys=True)
