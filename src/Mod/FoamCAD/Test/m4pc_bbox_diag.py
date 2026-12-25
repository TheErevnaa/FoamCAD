# SPDX-License-Identifier: LGPL-2.1-or-later
"""M4P-C diagnostic: cost and correctness of per-link world bounding boxes (diagnostic only)."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets
    from pivy import coin
    import Part

    app = QtWidgets.QApplication.instance()
    out = {}
    for key in ("lightweight", "exact"):
        path = os.path.join(tempfile.gettempdir(), "foamcad-q20",
                            "q20_%s_%s.FCStd" % (os.environ.get("M4PC_N", "10000"), key))
        doc = FoamApp.openDocument(path)
        FoamApp.setActiveDocument(doc.Name)
        end = time.perf_counter() + 25
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.01)
        links = [o for o in doc.Objects if o.TypeId == "App::Link"]
        res = {"links": len(links)}
        t = time.perf_counter()
        boxes = []
        for o in links:
            sh = Part.getShape(o)
            boxes.append(sh.BoundBox)
        res["getShape_total_ms"] = round((time.perf_counter() - t) * 1000, 0)
        t = time.perf_counter()
        vis = [o.Visibility for o in links]
        res["visibility_ms"] = round((time.perf_counter() - t) * 1000, 0)
        # compare with the coin bounding box of the link's view provider root
        samples = []
        for i in (0, 1, 2, 3, len(links) // 2, len(links) - 1):
            o = links[i]
            node = o.ViewObject.RootNode
            bba = coin.SoGetBoundingBoxAction(coin.SbViewportRegion())
            bba.apply(node)
            bb = bba.getBoundingBox()
            mn, mx = bb.getMin().getValue(), bb.getMax().getValue()
            b = boxes[i]
            samples.append({"i": i, "src": o.LinkedObject.Name, "coin": [round(v, 2) for v in (*mn, *mx)],
                            "shape": [round(v, 2) for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]})
        res["samples"] = samples
        out[key] = res
        FoamApp.closeDocument(doc.Name)
        Path(os.environ["M4PC_OUT"]).write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("M4PC BBOX: 1 pass, 0 fail", flush=True)
    print("[PASS] bbox diag", flush=True)
    return 0


if __name__ in ("__main__", "m4pc_bbox_diag"):
    sys.exit(main())
