# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 M4P-I diagnostic, which scene-graph cache is lost at selection change ~13.

Same 2,000-body document as m4p_h_click_diag_gui_check.py.  After each select/clear step it times a whole-scene
bbox action, a ray pick, and the bbox action on every body root separately (twice: the second pass shows whether the
per-body bbox caches hold).  Diagnostic only.
"""
import json
import os
import tempfile
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets
    from pivy import coin

    module = Path(__file__).resolve().parents[1]
    for path in (str(module), str(module / "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from viewport_fixture import Fixture

    out = Path(os.environ.get("FOAMCAD_M4PI_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-m4pi_flip_diag_gui_check")))
    out.mkdir(parents=True, exist_ok=True)  # W7-X27: the record was lost when the evidence folder was new
    app =QtWidgets.QApplication.instance()
    rec = {}

    def ms(t0):
        return (time.perf_counter() - t0) * 1000.0

    def settle(span=60):
        end = time.perf_counter() + span / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.003)

    import Part
    fx = Fixture(name="m4pi_flip")
    fx.wait(600)
    point = fx.visible_faces()[sorted(fx.visible_faces())[0]]
    settle(1200)
    shape = Part.makeBox(5, 5, 5)
    for i in range(2000):
        o = fx.doc.addObject("Part::Feature", "Bulk%d" % i)
        o.Shape = shape
        o.Placement = FoamApp.Placement(FoamApp.Vector(200 + 8 * (i % 50), 8 * (i // 50), 0), FoamApp.Rotation())
        if i % 3 == 0:
            o.ViewObject.Visibility = False
    fx.doc.recompute()
    settle(1500)
    sg = fx.view.getSceneGraph()
    vp = fx.view.getViewer().getSoRenderManager().getViewportRegion()

    def find_big(node, depth=0):
        kids = node.getChildren() if hasattr(node, "getChildren") else None
        n = kids.getLength() if kids is not None else 0
        if n > 1500:
            return node
        for i in range(n if depth < 4 else 0):
            got = find_big(kids[i], depth + 1)
            if got is not None:
                return got
        return None

    big = find_big(sg)
    kids = big.getChildren()
    rec["big"] = [big.getTypeId().getName().getString(), kids.getLength()]
    rec["big_fields"] = {f: getattr(big, f).getValue() for f in ("renderCaching", "boundingBoxCaching", "renderCulling", "pickCulling") if hasattr(big, f)}
    k0 = kids[1]
    rec["child0"] = [k0.getTypeId().getName().getString(), {f: getattr(k0, f).getValue() for f in ("renderCaching", "boundingBoxCaching", "renderCulling", "pickCulling") if hasattr(k0, f)}]
    print("[INFO] big %s child %s" % (rec["big"], rec["child0"]), flush=True)

    def dump(node, depth=0, lines=None):
        lines = [] if lines is None else lines
        ch = node.getChildren() if hasattr(node, "getChildren") else None
        n = ch.getLength() if ch is not None else 0
        extra = ""
        if hasattr(node, "boundingBoxCaching"):
            extra = " bbc=%d rc=%d" % (node.boundingBoxCaching.getValue(), node.renderCaching.getValue())
        lines.append("%s%s(%d)%s" % ("  " * depth, node.getTypeId().getName().getString(), n, extra))
        for i in range(n):
            dump(ch[i], depth + 1, lines)
        return lines

    rec["body_tree"] = dump(kids[1])
    rec["hidden_body_tree"] = dump(kids[0])
    print("[INFO] body tree: %s" % rec["body_tree"], flush=True)
    print("[INFO] hidden body tree: %s" % rec["hidden_body_tree"], flush=True)

    def bbox_all(node):
        a = coin.SoGetBoundingBoxAction(vp)
        t0 = time.perf_counter()
        a.apply(node)
        return ms(t0)

    notes = {"count": 0, "triggers": {}}

    def on_notify(data, sensor):
        notes["count"] += 1
        try:
            tn = sensor.getTriggerNode()
            tf = sensor.getTriggerField()
            key = "%s/%s" % (tn.getTypeId().getName().getString() if tn else None, tf.getName().getString() if tf else None)
        except Exception as exc:  # noqa: BLE001
            key = "err:%s" % exc
        notes["triggers"][key] = notes["triggers"].get(key, 0) + 1

    sensors = []
    for idx in (1, 500, 1500):
        sensor = coin.SoNodeSensor(on_notify, None)
        sensor.setPriority(0)
        sensor.attach(kids[idx])
        sensors.append(sensor)

    rows = []
    for step in range(int(os.environ.get('FOAMCAD_M4PI_STEPS', '20'))):
        FoamGui.Selection.clearSelection()
        settle(60)
        FoamGui.Selection.addSelection(fx.doc.Name, "Box", "Face2")
        settle(60)
        t_whole = bbox_all(sg)
        t0 = time.perf_counter()
        fx.pick_at(point)
        t_pick = ms(t0)
        passes = []
        for _ in range(2):
            t0 = time.perf_counter()
            a = coin.SoGetBoundingBoxAction(vp)
            for i in range(kids.getLength()):
                a.apply(kids[i])
            passes.append(round(ms(t0), 1))
        slices = {}
        if step in (5, 8, 11, 12, 13, 16, 19):
            kidlist = [kids[i] for i in range(kids.getLength())]
            subsets = {
                "hidden_i%3==0": [k for k in kidlist if (k.getName().getString() or "").startswith("Bulk") and int(k.getName().getString()[4:] or 0) % 3 == 0] if False else None,
            }
            groups = {"first500": kidlist[:500], "mid500": kidlist[1000:1500], "last500": kidlist[-500:]}
            for gname, members in groups.items():
                tmp = coin.SoSeparator()
                tmp.ref()
                tmp.boundingBoxCaching = coin.SoSeparator.OFF
                for m in members:
                    tmp.addChild(m)
                a = coin.SoGetBoundingBoxAction(vp)
                t0 = time.perf_counter()
                a.apply(tmp)
                slices[gname] = round(ms(t0), 2)
                tmp.unref()
        # an independent plain scene: 500 separators with a cube, bbox twice (second pass uses the caches)
        if step in (5, 8, 11, 12, 13, 16, 19):
            if "plain" not in rec:
                plain = coin.SoSeparator()
                plain.ref()
                for _ in range(500):
                    sep = coin.SoSeparator()
                    sep.addChild(coin.SoCube())
                    plain.addChild(sep)
                rec["plain"] = True
                globals()["_plain"] = plain
            a = coin.SoGetBoundingBoxAction(vp)
            times = []
            for _ in range(3):
                globals()["_plain"].touch() if False else None
                t0 = time.perf_counter()
                a.apply(globals()["_plain"])
                times.append(round(ms(t0), 3))
            slices["plain_scene_ms"] = times
        rep = []
        for _ in range(int(os.environ.get("FOAMCAD_M4PI_REPEAT", "3")) if step >= int(os.environ.get("FOAMCAD_M4PI_REPEAT_FROM", "0")) else 0):
            a = coin.SoGetBoundingBoxAction(vp)
            t0 = time.perf_counter()
            a.apply(big)
            rep.append(round(ms(t0), 2))
        slices["big_repeat_ms"] = rep
        slices["notify"] = dict(notes["triggers"])
        notes["triggers"].clear()
        row = {"slices_ms": slices, "step": step, "whole_bbox_ms": round(t_whole, 1), "pick_ms": round(t_pick, 1), "per_child_bbox_passes_ms": passes}
        rows.append(row)
        print("[INFO] %s" % row, flush=True)
    rec["rows"] = rows
    FoamGui.Selection.clearSelection()
    fx.close()
    (out / "flip-diag.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    print("[PASS] flip diag recorded", flush=True)
    return 0


if __name__ in ("__main__", "m4pi_flip_diag_gui_check"):
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
