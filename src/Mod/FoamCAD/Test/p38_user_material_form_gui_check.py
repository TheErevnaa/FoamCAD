# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-038 F-10-10, the User Material form.

"Öl" and "Äl" are two materials, "钢" is accepted, a material picked in the form and renamed stays the same one, a
part that uses it keeps it, Esc saves nothing. Then F-10-3 in the window: a face colour is on its face in the view
after an edit, undo, redo, save and reopen. The materials the check saves are deleted at the end.
"""
import os
import sys
import tempfile
import threading
import time
import traceback
import uuid
from pathlib import Path

threading.Timer(420, lambda: os._exit(9)).start()
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    from foamcad.cad import material_library as ml
    from foamcad.facade import Quantity
    from Gui import commands
    from job_wait import resolve, wait_idle

    counts = [0, 0]
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    mm = lambda value: Quantity(float(value), "mm")  # noqa: E731

    def check(label, ok, detail=""):
        counts[0 if ok else 1] += 1
        print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + ascii(detail)) if detail != "" else ""),
              flush=True)

    def answer():  # a question nobody expects must not hold the run
        box = app.activeModalWidget()
        if box is not None:
            check("no unexpected dialog", False, (box.windowTitle(), getattr(box, "text", lambda: "")()))
            box.reject()

    watch = QtCore.QTimer()
    watch.timeout.connect(answer)
    watch.start(3000)

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        wait_idle(60.0)

    def run(op, **params):
        result = resolve(commands.invoke(op, **params))
        settle(0.3)
        if not result.succeeded:
            raise RuntimeError("%s: %s" % (op, result.message))
        return result

    def dock():
        found = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return found if found is not None and found.isVisible() else None

    def form(name, density, pick=None, save=True):
        """Fill the form as a person does; what Done answered (None after Esc)."""
        FoamGui.Selection.clearSelection()
        FoamGui.runCommand("FoamCAD_MaterialUser")
        settle(0.6)
        panel = dock()
        fields = panel._foamcad_fields
        if pick is not None:
            box = fields["edit"][0]
            box.setCurrentIndex(box.findText(pick))
            settle(0.2)
        for field, text in (("name", name), ("source", "p38 check")):
            fields[field][0].setText(text)
            fields[field][0].textEdited.emit(text)
        fields["density"][0].setValue(density)
        settle(0.2)
        result = None
        if save:
            result = resolve(panel._foamcad_apply())
            settle(0.4)
        if dock() is not None:
            dock().close()
        settle(0.3)
        return result

    def mine():
        return {e.name: (e.id, e.density_kg_m3) for e in ml.library().entries if e.user and tag in e.name}

    tag = uuid.uuid4().hex[:6]
    folder = Path(tempfile.mkdtemp(prefix="p38_form_"))
    documents = []
    try:
        document = FoamApp.newDocument("P38Form")
        documents.append(document)
        settle()
        oil, eel, steel = ("%s %s" % (word, tag) for word in ("Öl", "Äl", "钢"))
        form("Alloy %s" % tag, 1000.0)
        check("control: a plain name is saved", mine().get("Alloy %s" % tag, ("", 0))[1] == 1000.0, mine())
        form(oil, 870.0)
        form(eel, 910.0)
        check("Öl and Äl are two materials with their own densities",
              (mine().get(oil, ("", 0))[1], mine().get(eel, ("", 0))[1]) == (870.0, 910.0), mine())
        answered = form(steel, 7850.0)
        check("a name in Chinese characters is accepted", mine().get(steel, ("", 0))[1] == 7850.0,
              getattr(answered, "message", None) or mine())
        made = run("CAD.PRIMITIVE.CREATE", kind="box", name="Part", length=mm(10), width=mm(10), height=mm(10))
        body = document.getObject(made.created[0].identifier)
        ident = mine()[oil][0]
        run("CAD.MATERIAL.SET", objects=[body.Name], material=ident)
        before = len(mine())
        label = next(e.label for e in ml.library().entries if e.id == ident)
        form("Heizöl %s" % tag, 860.0, pick=label)
        check("a material picked and renamed stays the same one", len(mine()) == before
              and mine().get("Heizöl %s" % tag) == (ident, 860.0) and oil not in mine(), mine())
        check("the part still uses it", body.FoamCADMaterialId == ident and ml.library().get(ident) is not None)
        before = mine()
        form("Never %s" % tag, 1.0, save=False)
        check("closing the form saves nothing", mine() == before)

        # ---- F-10-3 in the window
        block = run("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(40), width=mm(40), height=mm(40))
        base = document.getObject(block.created[0].identifier)
        tool = document.addObject("Part::Cylinder", "Drill")
        tool.Radius, tool.Height = 5, 60
        tool.Placement.Base = FoamApp.Vector(20, 20, -10)
        cut = document.addObject("Part::Cut", "Holed")
        cut.Base, cut.Tool = base, tool
        document.recompute()
        settle()

        def top(obj):
            return next(i for i, f in enumerate(obj.Shape.Faces) if abs(f.CenterOfMass.z - 40) < 1e-6
                        and f.BoundBox.ZLength < 1e-6)

        def red(obj):
            rows = obj.ViewObject.ShapeAppearance
            return [i for i, m in enumerate(rows) if m.DiffuseColor[0] > 0.9 and m.DiffuseColor[1] < 0.1]

        def shown(label, obj):
            check(label, red(obj) == [top(obj)], (red(obj), top(obj), len(obj.ViewObject.ShapeAppearance)))

        run("CAD.APPEARANCE.SET", objects=[cut.Name], faces=[top(cut) + 1], color="#ff0000")
        shown("control: the top is red", cut)
        document.openTransaction("move the drill")
        tool.Placement.Base = FoamApp.Vector(100, 20, -10)
        document.recompute()
        document.commitTransaction()
        settle()
        shown("the hole goes: the red is on the top", cut)
        document.undo()
        settle()
        shown("undo: on the top", cut)
        document.redo()
        settle()
        shown("redo: on the top", cut)
        document.undo()
        settle()

        def side(obj):  # the face at x = 40
            return next(i for i, f in enumerate(obj.Shape.Faces, 1) if abs(f.CenterOfMass.x - 40) < 1e-6
                        and f.BoundBox.XLength < 1e-6)

        run("CAD.VISIBILITY.FACES", targets=[{"object": cut.Name, "faces": [side(cut)]}], visible=False)
        run("CAD.FEATURE.SET", object=tool.Name, property="Height", value=mm(5))
        check("the hole goes by a dimension", len(cut.Shape.Faces) == 6, len(cut.Shape.Faces))
        shown("the hole goes by a dimension: the red is on the top", cut)
        check("and the hidden side is still the hidden one", list(cut.FoamCADHiddenFaces) == [side(cut)],
              (list(cut.FoamCADHiddenFaces), side(cut)))
        path = str(folder / "colour.FCStd")
        document.saveAs(path)
        FoamApp.closeDocument(document.Name)
        documents.remove(document)
        settle()
        document = FoamApp.openDocument(path)
        documents.append(document)
        settle(1.0)
        shown("saved and opened again: on the top", document.getObject("Holed"))
    except Exception:
        check("runs to its end", False, traceback.format_exc()[-900:])
    finally:
        watch.stop()
        user = ml.default_user_folder()
        for entry in [e for e in ml.library().entries if e.user and tag in e.name]:
            (Path(user) / Path(entry.file).name).unlink(missing_ok=True)
        ml.library(reload=True)
        for document in documents:
            FoamApp.closeDocument(document.Name)
    print("P38 USER MATERIAL FORM: %d pass, %d fail" % tuple(counts), flush=True)
    return 1 if counts[1] else 0


if __name__ in ("__main__", "p38_user_material_form_gui_check"):
    sys.exit(main())
