# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-028 parity lane PC, the texture rows, through Display > Appearance.
Prints [PASS]/[FAIL] per parity row id.

On a 100 mm box: the form shows the texture choices as picture tiles and a tile click picks it (TX16); a picture
in Your texture folder joins the gallery under its upstream label and OK lays it on (TX19, with the preference
row and its Choose… button); Default look also puts back the line, point, lighting and draw style a new body has
(TX23); the form carries upstream's box-projection note and the Objects / Texture chips (TX25).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

from job_wait import wait_idle  # noqa: E402


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import preferences_page
    from Gui.scene_fx import offthread
    from foamcad.cad import appearance_style as style
    from foamcad.scene import model as m
    from foamcad.scene import textures as tx

    app = QtWidgets.QApplication.instance()
    passed = failed = 0

    def check(row, label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s %s" % ("PASS" if condition else "FAIL", row, label), flush=True)

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def drain(timeout=60.0):
        end = time.time() + timeout
        while time.time() < end:
            app.processEvents()
            if not offthread.busy() and wait_idle(1.0):
                settle(0.3)
                if not offthread.busy():
                    return True
            time.sleep(0.01)
        return False

    def dialog_now():
        return next((w for w in _qt_live.top_level_widgets() if w.objectName() == "FoamCADAppearanceDialog"
                     and w.isVisible()), None)

    def open_form():
        FoamGui.runCommand("FoamCAD_Appearance", 0)
        end = time.time() + 10
        while time.time() < end:
            settle(0.1)
            dialog = dialog_now()
            if dialog is not None:
                drain()
                return dialog
        return None

    group = FoamApp.ParamGet(m.PREFERENCES_PATH)
    folder_before = group.GetString(tx.USER_FOLDER_KEY, "")
    folder = Path(tempfile.mkdtemp(prefix="p28pc-tex-"))
    picture = folder / "oak_floor-darkWalnut.png"
    picture.write_bytes(tx.gallery_png("Wood", 64))
    doc = None
    try:
        group.SetString(tx.USER_FOLDER_KEY, str(folder))
        doc = FoamApp.newDocument("P28PCTex")
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(100, 100, 100)
        doc.recompute()
        FoamGui.activeView().viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(box)

        # ---- TX16, TX25: tiles, note, chips -----------------------------------------------
        dialog = open_form()
        if dialog is None:
            raise RuntimeError("the Appearance form did not open")
        rows = dialog._foamcad_texture
        tiles = dialog.findChild(QtWidgets.QListWidget, "FoamCADAppearanceTextureGallery")
        names = [tiles.item(i).data(QtCore.Qt.UserRole) for i in range(tiles.count())] if tiles else []
        check("TX16", "the texture choices are tiles (%s)" % names,
              tiles is not None and names[:1 + len(m.TEXTURE_GALLERY)] == [m.TEXTURE_NONE, *m.TEXTURE_GALLERY])
        drawn = [tiles.item(i).data(QtCore.Qt.UserRole) for i in range(tiles.count())
                 if not tiles.item(i).icon().isNull()] if tiles else []
        check("TX16", "the gallery tiles show their pictures (%s)" % drawn,
              all(name in drawn for name in m.TEXTURE_GALLERY))
        if tiles is not None:
            item = tiles.item(names.index(m.TEXTURE_GALLERY[1]))
            tiles.itemClicked.emit(item)
            drain()
        check("TX16", "a tile click picks it (%s)" % rows["combo"].currentText(),
              rows["combo"].currentText() == m.TEXTURE_GALLERY[1])
        note = dialog.findChild(QtWidgets.QLabel, "FoamCADAppearanceTextureNote")
        check("TX25", "the box-projection note (%s)" % (note.text() if note else None),
              note is not None and "Box projection" in note.text())
        chips = dialog.findChild(QtWidgets.QLabel, "FoamCADAppearanceTextureChips")
        check("TX25", "the chips name the objects and the picture size (%s)" % (chips.text() if chips else None),
              chips is not None and "1" in chips.text() and "%d × %d px" % (tx.GALLERY_PIXELS, tx.GALLERY_PIXELS)
              in chips.text())

        # ---- TX19: Your texture folder ---------------------------------------------------
        label = tx.image_label(picture.name)
        offered = [rows["combo"].itemText(i) for i in range(rows["combo"].count())]
        check("TX19", "the folder's picture joins the gallery as '%s' (%s)" % (label, offered), label in offered
              and label in names)
        rows["combo"].setCurrentText(label)
        drain()
        check("TX25", "the chips follow the folder picture (%s)" % (chips.text() if chips else None),
              chips is not None and "64 × 64 px" in chips.text())
        dialog.accept()
        drain()
        wait_idle()
        check("TX19", "OK lays the folder picture on (%s)" % (tx.source_name(box) if tx.has_texture(box) else None),
              tx.has_texture(box) and tx.source_name(box) == picture.name)
        dialog = open_form()
        rows = dialog._foamcad_texture if dialog is not None else None
        check("TX19", "the form opens on the folder picture (%s)" % (rows["combo"].currentText() if rows else None),
              rows is not None and rows["combo"].currentText() == label)
        if dialog is not None:
            dialog.reject()
            drain()
        page = preferences_page.PreferencesPage()
        edit = page.form.findChild(QtWidgets.QLineEdit, "FoamCADPref_" + tx.USER_FOLDER_KEY)
        choose = page.form.findChild(QtWidgets.QPushButton, "FoamCADPref_UserTextureDirChoose")
        page.loadSettings()
        check("TX19", "the preferences show Your texture folder with Choose… (%s)" % (edit.text() if edit else None),
              edit is not None and choose is not None and Path(edit.text()) == folder)
        page.form.deleteLater()

        # ---- TX23: the full Default look ------------------------------------------------
        vobj = box.ViewObject
        vobj.Lighting = "One side"
        vobj.DrawStyle = "Dashed"
        vobj.PointSize = 6
        dialog = open_form()
        rows = dialog._foamcad_texture
        rows["default_look"].click()
        drain()
        dialog.accept()
        drain()
        wait_idle()
        view = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
        width = float(view.GetInt("DefaultShapeLineWidth", 2))
        points = float(view.GetInt("DefaultShapePointSize", 2))
        stored = float(getattr(box, style.LINE_WIDTH_PROPERTY, -1))
        check("TX23", "Default look takes the texture away and sets the line width %g (%g)" % (width, stored),
              not tx.has_texture(box) and abs(stored - width) < 1e-6)
        check("TX23", "and two-sided lighting, solid lines, point size %g (%s, %s, %s)" % (
            points, vobj.Lighting, vobj.DrawStyle, vobj.PointSize),
            vobj.Lighting == "Two side" and vobj.DrawStyle == "Solid" and abs(float(vobj.PointSize) - points) < 1e-6)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("ALL", "the check ran to the end", False)
    finally:
        group.SetString(tx.USER_FOLDER_KEY, folder_before)
        dialog = dialog_now()
        if dialog is not None:
            dialog.reject()
        if doc is not None:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
        try:
            picture.unlink()
            os.rmdir(folder)
        except OSError:
            pass
    print("P28 PC textures GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p28_pc_textures_gui_check"):
    sys.exit(main())
