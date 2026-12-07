# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-051, a native colour change on a
body coloured by CAD.APPEARANCE.SET must not be undone by FoamCAD.

The stored colour (``FoamCADColor``) is put back on the view provider when the
GUI opens a document authored headless (BUG-043). It must not overwrite a
colour the user chose later with native Set Appearance: not on a document
switch, not on a re-run of the activation repair, not after save and reopen.
A new CAD.APPEARANCE.SET still wins, and a headless-stored colour still shows
on open.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from Gui import assembly_ui
    from foamcad.cad.assembly_operations import apply_appearance
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def shown(obj):
        return tuple(round(c, 3) for c in tuple(obj.ViewObject.ShapeColor)[:3])

    def native_colour(obj, rgb):
        """What the native Set Appearance dialog writes: the material's diffuse colour."""
        materials = list(obj.ViewObject.ShapeAppearance)
        materials[0].DiffuseColor = tuple(rgb) + (0.0,)
        obj.ViewObject.ShapeAppearance = tuple(materials)
        settle(0.2)

    def activate(name):
        FoamApp.setActiveDocument(name)
        FoamGui.setActiveDocument(name)
        settle(1.0)

    def reopen(document):
        path = document.FileName
        FoamApp.closeDocument(document.Name)
        settle(0.5)
        document = FoamApp.openDocument(path)
        settle(1.5)  # the activation repair waits for the restore on a timer
        return document

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    green, blue, red = (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)
    folder = Path(tempfile.mkdtemp(prefix="foamcad-bug051-"))
    doc = other = headless = None
    try:
        doc = FoamApp.newDocument("AppearanceRevert")
        activate(doc.Name)
        body = doc.getObject(run("CAD.PRIMITIVE.CREATE", kind="box", name="Body", length=mm(10),
                                 width=mm(10), height=mm(10)).created[0].identifier)
        run("CAD.APPEARANCE.SET", objects=[body.Name], color="#00ff00")
        settle()
        check("CAD.APPEARANCE.SET shows green (%s)" % (shown(body),), shown(body) == green)

        native_colour(body, blue)
        check("native Set Appearance shows blue (%s)" % (shown(body),), shown(body) == blue)

        # The activation repair as it ran on every activation before the fix.
        apply_appearance(list(doc.Objects))
        assembly_ui._JointViewRepair.repair(doc)
        settle()
        check("re-running the activation repair keeps blue (%s)" % (shown(body),),
              shown(body) == blue)
        if shown(body) != blue:  # keep the later steps independent of this one
            native_colour(body, blue)

        other = FoamApp.newDocument("AppearanceRevertOther")
        activate(other.Name)
        activate(doc.Name)
        check("a document switch keeps blue (%s)" % (shown(body),), shown(body) == blue)

        doc.saveAs(str(folder / "revert.FCStd"))
        doc = reopen(doc)
        body = doc.getObject("Body")
        activate(doc.Name)
        check("save and reopen keeps the native blue (%s, stored %s)"
              % (shown(body), tuple(round(c, 3) for c in tuple(body.FoamCADColor)[:3])),
              shown(body) == blue)

        run("CAD.APPEARANCE.SET", objects=[body.Name], color="#ff0000")
        settle()
        check("a later CAD.APPEARANCE.SET still wins (%s)" % (shown(body),), shown(body) == red)
        native_colour(body, blue)
        run("CAD.APPEARANCE.SET", objects=[body.Name], color="#ff0000")
        settle()
        check("re-setting the same stored colour after a native change wins (%s)" % (shown(body),),
              shown(body) == red)

        # BUG-043 path: a colour stored without the GUI showing it (headless
        # set) appears when the document is opened.
        headless = FoamApp.newDocument("AppearanceHeadless")
        activate(headless.Name)
        doc_box = headless.addObject("Part::Box", "Plain")
        headless.recompute()
        doc_box.addProperty("App::PropertyColor", "FoamCADColor", "FoamCAD", "", 8 | 16)
        doc_box.addProperty("App::PropertyPercent", "FoamCADTransparency", "FoamCAD", "", 8 | 16)
        doc_box.FoamCADColor = (1.0, 0.0, 1.0)
        headless.saveAs(str(folder / "headless.FCStd"))
        headless = reopen(headless)
        plain = headless.getObject("Plain")
        activate(headless.Name)
        check("a headless-stored colour shows on open (%s)" % (shown(plain),),
              shown(plain) == (1.0, 0.0, 1.0))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for d in (doc, other, headless):
            try:
                if d is not None and FoamApp.getDocument(d.Name):
                    FoamApp.closeDocument(d.Name)
            except Exception:  # noqa: BLE001 - already closed
                pass
    print("APPEARANCE REVERT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "appearance_revert_gui_check"):
    sys.exit(main())
