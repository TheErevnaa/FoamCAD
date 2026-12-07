# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AA, BUG-3550/3575/3770 (R505): a coloured body keeps its colour after Fillet, Pull and Scale.

CAD.FILLET and DIRECT.PULL.PLANAR run scheduled: the worker carries the stored colour (FoamCADColor) onto the new
object, but the master view of an object created by the merge was never painted, so the result showed the default
grey. ``rebind_proxies`` now paints a merged object whose stored colour the change set carried. On 1cdc81ad5e the
last two checks fail.

Run: python Distribution/gui_evidence.py --script Test/p27aa_r505_colour_fillet_pull_gui_check.py
"""
from job_wait import resolve as _settled  # noqa: E402
import sys
import time
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=1.0):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        settle()
        return result

    def shown(obj):
        return tuple(round(c, 3) for c in tuple(obj.ViewObject.ShapeColor)[:3])

    def top_face(obj):
        shape = obj.Shape
        z = shape.BoundBox.ZMax
        for i, face in enumerate(shape.Faces, 1):
            if type(face.Surface).__name__ == "Plane" and abs(face.BoundBox.ZMin - z) < 1e-7 \
                    and abs(face.BoundBox.ZMax - z) < 1e-7:
                return i
        raise RuntimeError("no top face on " + obj.Name)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    red = (1.0, 0.0, 0.0)
    doc = FoamApp.newDocument("P27AA_R505")
    FoamGui.setActiveDocument(doc.Name)
    try:
        box = doc.getObject(run("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(40), width=mm(30),
                                height=mm(20)).created[0].identifier)
        run("CAD.APPEARANCE.SET", objects=[box.Name], color="#ff0000")
        check("the block shows red %s" % (shown(box),), shown(box) == red)
        vertical = [i for i, e in enumerate(box.Shape.Edges, 1)
                    if abs(e.BoundBox.ZLength - 20) < 1e-7 and e.BoundBox.XLength < 1e-7]
        fillet = doc.getObject(run("CAD.FILLET", base=box.Name, edges=vertical, radius=mm(3),
                                   name="Fillet").created[0].identifier)
        check("the fillet shows red %s (stored %s)" % (shown(fillet), getattr(fillet, "FoamCADColor", None)),
              shown(fillet) == red)
        pulled = run("DIRECT.PULL.PLANAR", base=fillet.Name, faces=[top_face(fillet)], distance=mm(5))
        names = [ref.identifier for ref in list(pulled.created) + list(pulled.modified)]
        result = next((doc.getObject(n) for n in names if doc.getObject(n) is not None
                       and getattr(doc.getObject(n), "Visibility", False)), None)
        check("the pull made a shown result (%s)" % (names,), result is not None)
        if result is not None:
            check("the pulled result shows red %s (stored %s)" % (shown(result), getattr(result, "FoamCADColor", None)),
                  shown(result) == red)
            # BUG-3770: Scale of the coloured result keeps the colour too (PLAN-027 AK)
            scaled = run("CAD.SCALE", target=result.Name, factor=1.5)
            names = [ref.identifier for ref in scaled.created]
            made = next((doc.getObject(n) for n in names if doc.getObject(n) is not None
                         and getattr(doc.getObject(n), "Visibility", False)), None)
            check("the scaled result shows red %s (%s)" % (shown(made) if made is not None else None, names),
                  made is not None and shown(made) == red)
            if made is not None:  # BUG-3770: a Scale copy keeps the source's colour as well
                copied = run("CAD.SCALE", target=made.Name, factor=0.5, copy=True, name="ScaledCopy")
                names = [ref.identifier for ref in copied.created]
                copy = next((doc.getObject(n) for n in names if doc.getObject(n) is not None), None)
                check("the scaled copy shows red %s (%s)" % (shown(copy) if copy is not None else None, names),
                      copy is not None and shown(copy) == red)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("R505 COLOUR AFTER FILLET+PULL: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p27aa_r505_colour_fillet_pull_gui_check"):
    sys.exit(main())
