# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-028 lane PI, the scene icons and the generated textures in the GUI.
Prints [PASS]/[FAIL] per parity row id and writes pictures to FOAMCAD_P28_PI_OUT (default: temp folder).

The Display ribbon's Scene group shows ShowRoom 1.3.0's own icon files, unchanged (OT05-OT10, OT12-OT16, GR27);
the Scene object's tree entry shows ShowRoom's scene folder icon (SC15, OT17); a sun, a spot and a point light each
get ShowRoom's own painted badge (GZ01);
the Appearance form's gallery is a tile grid with None, the six pictures and the Custom tile (TX16); a 100 mm cube
under the default lights is captured with each of the six textures, its colour (relief baked in) and the roughness map's sheen (TX13).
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

from job_wait import resolve, wait_idle  # noqa: E402


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from Gui.icon_map import icon_path
    from Gui.scene_fx import gizmo_images, offthread, texture_view
    from foamcad.scene import model as m
    from foamcad.scene import objects as so
    from foamcad.scene import texture_gen as gen
    from foamcad.scene import textures as tx

    output = Path(os.environ.get("FOAMCAD_P28_PI_OUT") or os.path.join(tempfile.gettempdir(), "foamcad-p28-pi"))
    output.mkdir(parents=True, exist_ok=True)
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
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

    def same_icon(icon, key, side=16):
        want = QtGui.QIcon(icon_path(key)).pixmap(side, side).toImage()
        got = icon.pixmap(side, side).toImage().convertToFormat(want.format())
        return not icon.isNull() and got == want

    showroom = Path(os.environ.get("FOAMCAD_SHOWROOM_SRC", "F:/fOAMcad WORKTREES/showroom-upstream"))

    def showroom_file(key):
        """True when the file the GUI loads for `key` is byte-for-byte ShowRoom's own icon of that name."""
        loaded = Path(icon_path(key))
        original = showroom / "Resources" / "Icons" / loaded.name
        return loaded.is_file() and original.is_file() and loaded.read_bytes() == original.read_bytes()

    def keep(icon, key):
        for side in (16, 24, 32):  # the real widget's pictures, for the ShowRoom-vs-FoamCAD sheet
            icon.pixmap(side, side).save(str(output / ("icon-%s-%d.png" % (key, side))))

    doc = None
    try:
        doc = FoamApp.newDocument("P28PIArt")
        box = doc.addObject("Part::Feature", "Cube")
        box.Shape = Part.makeBox(100, 100, 100)
        doc.recompute()
        FoamGui.activeView().viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        drain()

        # ---- the ribbon's Scene group ------------------------------------------------------------
        page = window.findChild(QtWidgets.QWidget, "FoamCADRibbonPage_Display")
        tabs = page.parent()
        while tabs is not None and not isinstance(tabs, QtWidgets.QTabWidget):
            tabs = tabs.parent()
        if tabs is not None:
            tabs.setCurrentWidget(page if tabs.indexOf(page) >= 0 else page.parent())
        settle(0.5)
        group = window.findChild(QtWidgets.QWidget, "FoamCADRibbonGroup_Display_Scene")
        check("OT05", "the Display ribbon has the Scene group", group is not None)
        expected = {"FoamCAD_SceneShadows": "sceneshadows", "FoamCAD_SceneShadowCatcher": "scenecatcher",
                    "FoamCAD_SceneAmbientOcclusion": "sceneao", "FoamCAD_SceneSettings": "scenesettings",
                    "FoamCAD_SceneLights": "scenelight", "FoamCAD_DynamicGrid": "scenegrid",
                    "FoamCAD_TurntableLive": "turntablelive"}
        rows = {"FoamCAD_SceneShadows": "OT12", "FoamCAD_SceneShadowCatcher": "OT13",
                "FoamCAD_SceneAmbientOcclusion": "OT14", "FoamCAD_SceneSettings": "OT05",
                "FoamCAD_SceneLights": "OT06", "FoamCAD_DynamicGrid": "GR27", "FoamCAD_TurntableLive": "OT15"}
        buttons = {b.objectName()[len("FoamCADRibbon_"):]: b for b in (group.findChildren(QtWidgets.QToolButton)
                                                                      if group else [])}
        for action, key in expected.items():
            button = buttons.get(action)
            check(rows[action], "%s shows ShowRoom's %s, unchanged" % (action, Path(icon_path(key)).name),
                  button is not None and same_icon(button.icon(), key, 32) and showroom_file(key))
            if button is not None:
                keep(button.icon(), key)
        menu = window.findChild(QtWidgets.QMenu, "FoamCADRibbon_FoamCAD_SceneLights_Menu")
        menu_keys = {"FoamCAD_AddSunLight": ("OT06", "scenesun"), "FoamCAD_AddSpotLight": ("OT07", "scenespot"),
                     "FoamCAD_AddPointLight": ("OT08", "scenepoint"), "FoamCAD_RigThreePoint": ("OT09", "scenerig"),
                     "FoamCAD_RigStudio": ("OT10", "scenestudio"), "FoamCAD_RigSun": ("OT10", "scenesunrig")}
        entries = {a.objectName()[len("FoamCADRibbonMenu_"):]: a for a in (menu.actions() if menu else [])}
        for action, (row, key) in menu_keys.items():
            entry = entries.get(action)
            check(row, "Lights menu: %s shows ShowRoom's %s, unchanged" % (action, Path(icon_path(key)).name),
                  entry is not None and same_icon(entry.icon(), key) and showroom_file(key))
            if entry is not None:
                keep(entry.icon(), key)
        if group is not None:
            group.grab().save(str(output / "pi-ribbon-scene.png"))

        # ---- the Appearance form's gallery (TX16) and icon (OT16) -----------------------------------
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(box)
        FoamGui.runCommand("FoamCAD_Appearance", 0)
        dialog = None
        end = time.time() + 10
        while time.time() < end and dialog is None:
            settle(0.1)
            dialog = next((w for w in _qt_live.top_level_widgets() if w.objectName() == "FoamCADAppearanceDialog"
                           and w.isVisible()), None)
        drain()
        tiles = dialog.findChild(QtWidgets.QListWidget, "FoamCADAppearanceTextureGallery") if dialog else None
        names = [tiles.item(i).data(QtCore.Qt.UserRole) for i in range(tiles.count())] if tiles else []
        check("TX16", "the gallery tiles: None, the six pictures, Custom last (%s)" % names,
              names[:7] == [m.TEXTURE_NONE, *m.TEXTURE_GALLERY] and names[-1].startswith("Your image"))
        drawn = [tiles.item(i).data(QtCore.Qt.UserRole) for i in range(tiles.count())
                 if not tiles.item(i).icon().isNull()] if tiles else []
        check("TX16", "every picture tile and the Custom tile show a thumbnail (%s)" % drawn,
              all(n in drawn for n in m.TEXTURE_GALLERY) and bool(names) and names[-1] in drawn)
        if dialog is not None:
            dialog.grab().save(str(output / "pi-appearance-gallery.png"))
            dialog.reject()
            drain()
        appearance = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Appearance")
        check("OT16", "the ribbon's Appearance button shows ShowRoom's Appearance.svg, unchanged",
              appearance is not None and same_icon(appearance.icon(), "appearance", 32) and showroom_file("appearance"))
        if appearance is not None:
            keep(appearance.icon(), "appearance")

        # ---- lights: badges (GZ01) and the Scene object's tree icon (SC15, OT17) ----------------------
        for command in ("FoamCAD_AddSunLight", "FoamCAD_AddSpotLight", "FoamCAD_AddPointLight"):
            FoamGui.runCommand(command, 0)
            drain()
            wait_idle()
            drain()
        kinds = sorted({str(getattr(light, "Kind", "")) for light in so.lights_of(doc)})
        check("GZ01", "a sun, a spot and a point light were added (%s)" % kinds,
              {m.KIND_DIRECTIONAL, m.KIND_SPOT, m.KIND_POINT} <= set(kinds))
        check("GZ01", "the badge glyph is ShowRoom's painted drawing, with no override",
              not hasattr(gizmo_images, "_svg_glyph") and not hasattr(gizmo_images, "GLYPH_KEYS"))
        badges = sorted({key[1] for key in gizmo_images._cache if key[0] == "badge"})
        check("GZ01", "badges were painted for every kind (%s)" % badges,
              {m.KIND_DIRECTIONAL, m.KIND_SPOT, m.KIND_POINT} <= set(badges))
        warm = QtGui.QColor(gizmo_images.WARM)
        for kind in (m.KIND_DIRECTIONAL, m.KIND_SPOT, m.KIND_POINT):
            states = {k[2]: v for k, v in gizmo_images._cache.items() if k[:2] == ("badge", kind)}
            state = next((x for x in ("idle", "selected", "hover") if x in states), None)  # not ghost/off (faded)
            image = states.get(state)
            glyph = 0
            if image is not None:
                image.save(str(output / ("badge-%s.png" % kind)))
                glyph = sum(1 for y in range(image.height()) for x in range(image.width())
                            if abs(image.pixelColor(x, y).red() - warm.red()) < 24
                            and abs(image.pixelColor(x, y).green() - warm.green()) < 24
                            and image.pixelColor(x, y).alpha() > 200)
            check("GZ01", "the %s badge (%s) shows its warm glyph (%d px)" % (kind, state, glyph), glyph > 20)
        FoamGui.activeView().viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        drain()
        FoamGui.activeView().saveImage(str(output / "pi-light-badges.png"), 900, 600, "Current")
        scene = so.scene_of(doc)
        check("SC15", "the document has its Scene object", scene is not None)
        proxy = getattr(getattr(scene, "ViewObject", None), "Proxy", None)
        vp_icon = proxy.getIcon() if proxy is not None else ""
        check("SC15", "its view provider gives the scene folder icon (%s)" % vp_icon,
              Path(vp_icon).name == "FolderTreeIcon.svg" and showroom_file("scenefolder"))
        FoamGui.Selection.clearSelection()
        if scene is not None:
            FoamGui.Selection.addSelection(scene)
        settle(0.5)
        tree, item = None, None
        for candidate in window.findChildren(QtWidgets.QTreeWidget):
            chosen = [i for i in candidate.selectedItems() if i.text(0) == getattr(scene, "Label", None)]
            if candidate.isVisible() and chosen:
                tree, item = candidate, chosen[0]
                break
        shown, want, total, near = None, None, 0, 0
        if item is not None:
            icon = item.icon(0)
            sizes = icon.availableSizes()
            whole = icon.pixmap(sizes[-1] if sizes else QtCore.QSize(32, 16)).toImage()
            side = whole.height()  # the item's picture holds the eye and the icon side by side: the right square
            shown = whole.copy(whole.width() - side, 0, side, side).convertToFormat(QtGui.QImage.Format_RGBA8888)
            want = QtGui.QIcon(icon_path("scenefolder")).pixmap(side, side).toImage().convertToFormat(
                QtGui.QImage.Format_RGBA8888)
            shown.save(str(output / "pi-tree-scene-icon.png"))
            for y in range(side):
                for x in range(side):
                    if y < side // 2 or x >= side // 2:
                        continue  # the tree's own overlay (a tick) covers the top and right; the lower-left is ours
                    a, b = shown.pixelColor(x, y), want.pixelColor(x, y)
                    total += 1
                    near += max(abs(a.red() - b.red()), abs(a.green() - b.green()), abs(a.blue() - b.blue()),
                                abs(a.alpha() - b.alpha())) <= 32
        selected = [(t.objectName(), [i.text(0) for i in t.selectedItems()])
                    for t in window.findChildren(QtWidgets.QTreeWidget) if t.selectedItems()]
        check("OT17", "the tree shows the Scene with the folder icon (%d of %d pixels match; selected %s)"
              % (near, total, selected),
              item is not None and total and near >= 0.9 * total)
        FoamGui.Selection.clearSelection()
        if tree is not None:
            tree.grab().save(str(output / "pi-tree.png"))

        # ---- a cube with each texture under the default lights (TX13) ----------------------------------
        FoamGui.Selection.clearSelection()
        for name in m.TEXTURE_GALLERY:
            resolve(invoke("CAD.APPEARANCE.SET", objects=["Cube"], texture=name, texture_scale=100.0))
            drain(120.0)
            root = texture_view._child(box.ViewObject.RootNode, texture_view.NODE_NAME)
            material = texture_view._part(root, "Material") if root is not None else None
            stamp = texture_view._decoded.get((doc.Name, box.Name)) or ("", 0, 0, None)
            width = QtGui.QImageReader(stamp[0]).size().width() if stamp[0] else 0
            check("TX13", "%s: the %d px picture is laid on the cube" % (name, width),
                  width == gen.SHIPPED_PIXELS and stamp[-1] == name and tx.source_name(box) == name)
            shine = material.shininess.getValues()[0] if material is not None else -1.0
            want = max(0.05, 1.0 - tx.gallery_roughness(name))
            check("TX13", "%s: the sheen follows the roughness map (shininess %.2f, want %.2f)" % (name, shine, want),
                  abs(shine - want) < 1e-3)
            shipped = tx.shipped_map(name)
            check("TX13", "%s: loaded from the shipped map %s" % (name, shipped), shipped is not None)
            FoamGui.activeView().saveImage(str(output / ("pi-cube-%s.png" % gen.STEMS[name])), 800, 600, "Current")
        # the reference pictures (FOAMCAD_P28_PI_REFERENCE: a folder of <Name>.jpg) on the same cube, for the shots
        reference = os.environ.get("FOAMCAD_P28_PI_REFERENCE")
        for name in (m.TEXTURE_GALLERY if reference else ()):
            picture = Path(reference) / (name.title().replace(" ", "") + ".jpg")
            if picture.is_file():
                resolve(invoke("CAD.APPEARANCE.SET", objects=["Cube"], texture=str(picture), texture_scale=100.0))
                drain(120.0)
                FoamGui.activeView().saveImage(str(output / ("ref-cube-%s.png" % gen.STEMS[name])), 800, 600,
                                               "Current")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("ALL", "the check ran to the end", False)
    finally:
        if doc is not None:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("pictures in", output, flush=True)
    print("P28 PI scene art GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p28_pi_scene_art_gui_check"):
    sys.exit(main())
