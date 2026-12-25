# SPDX-License-Identifier: LGPL-2.1-or-later
"""Apply the `view_*` MCP tools to a live document's 3D view (ADR-MCP-001, MCP plan P4).

`LiveAgentSession` injects `apply` as the session's `view_controller`; it runs
on the GUI thread. Every tool uses the stock FoamCAD mechanism the matching
ribbon button uses (View3DInventorPy presets, Std_DrawStyle, Draft_ToggleGrid,
setAxisCross, ViewObject.BoundingBox, the Section View panel, region_display,
face focus, Select All / Select visible), but opens no transaction: the calls
change how the model is shown, never the model, so they make no undo step and
leave the document's modified flag as it was. The one exception is
`view_style random_color`, which runs Std_RandomColor and so records the same
undo step the Random Color button does. The arguments are already checked (`foamcad.agent.view_tools.validate`).
"""

from __future__ import annotations

from typing import Any


def _error(code: str, text: str):
    from foamcad.agent.errors import CadApiError, ErrorCode

    return CadApiError(ErrorCode[code], text)


def _view(document: Any) -> Any:
    import FoamGui

    gui_document = FoamGui.getDocument(document.Name)
    views = [gui_document.activeView(), *gui_document.mdiViewsOfType("Gui::View3DInventor")]
    view = next((v for v in views if v is not None and hasattr(v, "getCameraNode")), None)
    if view is None:
        raise _error("MISSING_REFERENCE", f"Document {document.Name!r} has no 3D view")
    return gui_document, view


class _Active:
    """Make *document*'s 3D view the active one, as the stock commands need,
    and put the user's active window back afterwards."""

    def __init__(self, document: Any, restore: bool = True) -> None:
        self.document, self.restore = document, restore

    def __enter__(self):
        import FoamGui
        from PySide import QtWidgets

        self.area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
        self.previous = self.area.activeSubWindow() if self.area is not None else None
        FoamGui.setActiveDocument(self.document.Name)
        FoamGui.activateView("Gui::View3DInventor", False)
        return self

    def __exit__(self, *_exc):
        if self.restore and self.previous is not None:
            try:
                self.area.setActiveSubWindow(self.previous)
            except RuntimeError:  # the window closed meanwhile
                pass


def _object(document: Any, name: str) -> Any:
    obj = document.getObject(name)
    if obj is None:
        labelled = document.getObjectsByLabel(name)
        obj = labelled[0] if len(labelled) == 1 else None
    if obj is None:
        raise _error("MISSING_REFERENCE", f"{name!r} is not an object in {document.Name!r}")
    return obj


def _shape_objects(document: Any, names: list[str] | None) -> list[Any]:
    if names:
        return [_object(document, name) for name in names]
    return [obj for obj in document.Objects
            if getattr(obj, "ViewObject", None) is not None and getattr(obj.ViewObject, "Visibility", False)
            and not getattr(getattr(obj, "Shape", None), "isNull", lambda: True)()]


def _plane(document: Any, reference: str) -> tuple[Any, Any, Any]:
    """(point, normal, rotation) in world mm of a planar face 'Obj.FaceN' or an object's placement.

    `rotation` takes +Z to the normal: a sketch keeps its own axes (as View
    Sketch does), a face gets the shortest turn.
    """
    import FoamApp

    name, _, sub = reference.partition(".")
    obj = _object(document, name)
    parents = FoamApp.Placement()
    placement = getattr(obj, "Placement", None)
    if placement is not None and hasattr(obj, "getGlobalPlacement"):
        parents = obj.getGlobalPlacement().multiply(placement.inverse())
    if not sub:
        if placement is None:
            raise _error("INVALID_INPUT", f"{name!r} has no placement; name a planar face 'Obj.FaceN'")
        world = parents.multiply(placement)
        normal = world.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        return world.Base, normal, world.Rotation
    if not sub.startswith("Face"):
        raise _error("INVALID_INPUT", f"{reference!r} is not a face; name a planar face 'Obj.FaceN'")
    try:
        face = obj.Shape.getElement(sub)
    except Exception:  # noqa: BLE001 - FoamCAD raises a bare exception for a bad index
        raise _error("MISSING_REFERENCE", f"{name!r} has no {sub}") from None
    if face.findPlane() is None:
        raise _error("INVALID_INPUT", f"{reference!r} is not planar; a section or alignment needs a plane")
    if not parents.isIdentity():
        face = face.transformed(parents.toMatrix())
    low_u, high_u, low_v, high_v = face.ParameterRange
    normal = face.normalAt((low_u + high_u) / 2, (low_v + high_v) / 2)
    return face.CenterOfMass, normal, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), normal)


def _style_of(view: Any, fallback) -> str | None:
    """*view*'s own draw style (its viewer's override mode). P24-W6C3: Std_DrawStyle's checked entry follows the
    active window, so after an agent call put the user's window back it named that window's style, not this one's.
    ``fallback()`` (the checked entry) only where the viewer cannot say."""
    try:
        return str(view.getViewer().getOverrideMode() or "") or "As Is"
    except (AttributeError, RuntimeError):
        return fallback()


def state(document: Any) -> dict[str, Any]:
    """What the view shows now: camera, draw style, overlays, section, region modes."""
    import FoamGui

    from . import region_display
    from .agent_session import _draw_style

    gui_document, view = _view(document)
    camera = view.getCameraNode()
    rotation = view.getCameraOrientation()
    snapper = getattr(FoamGui, "Snapper", None)
    grid = getattr(snapper, "grid", None) if snapper is not None else None
    regions = region_display.controller()
    return {"document": document.Name,
            "camera": {"type": view.getCameraType(), "orientation": [round(q, 6) for q in rotation.Q],
                       "position": [round(c, 4) for c in camera.position.getValue().getValue()],
                       "height": round(camera.height.getValue(), 4) if hasattr(camera, "height") else None,
                       "focal_distance": round(camera.focalDistance.getValue(), 4)},
            "style": _style_of(view, _draw_style),
            "axes": bool(view.hasAxisCross()),
            "grid": bool(getattr(grid, "Visible", False)),
            "section": bool(view.hasClippingPlane()) or section_state(document, view)["enabled"],
            "section_plane": section_state(document, view), "focus": focus_state(document),
            "regions": list(regions.active_modes) if regions.state()["document"] == document.Name else [],
            "selection_filter": _selection_filter(), "effects": _effects(view),
            "drawing_screen_mode": drawing_screen_mode()}


def _screen_mode_param() -> tuple[Any, str]:
    import FoamApp

    from foamcad.agent.view_tools import DRAWING_SCREEN_MODE_PARAM

    return FoamApp.ParamGet(DRAWING_SCREEN_MODE_PARAM[0]), DRAWING_SCREEN_MODE_PARAM[1]


def drawing_screen_mode() -> bool:
    """BUG-4039/4153: TechDraw Screen Mode (default off, as the C++ PreferencesGui::screenMode)."""
    group, key = _screen_mode_param()
    return bool(group.GetBool(key, False))


def set_drawing_screen_mode(enabled: bool) -> None:
    """Switch TechDraw Screen Mode; every open sheet's QGVPage observes the key and redraws."""
    group, key = _screen_mode_param()
    group.SetBool(key, bool(enabled))


def _effects(view: Any) -> list[str]:
    """PLAN-028 A3: the viewport effects the view draws now (shadows, shadow_catcher, ambient_occlusion)."""
    from .scene_fx import rig

    return rig.effects_in(view)


def _selection_filter() -> str:
    """The status bar's selection filter chip (BUG-3253: MCP reads it back from every view tool's state)."""
    from .statusbar import selection_filter

    return selection_filter()


def _section_dock() -> Any:
    """The Section View panel's dock, or None when it was never opened (it is not created here)."""
    import FoamGui
    from PySide import QtWidgets

    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADSectionEdit")
    return dock if dock is not None and hasattr(dock, "_foamcad_axis") else None


def section_state(document: Any, view: Any = None) -> dict[str, Any]:
    """BUG-2781: the section on *document*'s view, as view_section states it.

    source "panel" is the Section View panel's clip (point, normal to the hidden side, cap, flip as the panel
    shows them); "native" is a stock clipping plane: the Section Planes dialog's (Std_ToggleClipPlane), read
    back as the first of `planes` (BUG-3208), or a view_capture clip; None is no section.
    """
    from foamcad.cad.section_cap import view_from_panel

    from . import panel

    if view is None:
        _gui_document, view = _view(document)
    dock = _section_dock()
    clip = getattr(dock, "_foamcad_clip", None) if dock is not None else None
    graph = view.getSceneGraph() if hasattr(view, "getSceneGraph") else None
    if clip is not None and graph is not None and graph.findChild(clip) >= 0:
        point, normal = view_from_panel(*panel._section_plane(dock))
        return {"enabled": True, "source": "panel", "point": [round(c, 6) + 0.0 for c in point],
                "normal": [round(c, 6) + 0.0 for c in normal], "cap": bool(dock._foamcad_cap.isChecked()),
                "caps": len(getattr(dock, "_foamcad_cap_nodes", ()) or ()),
                "flip": bool(dock._foamcad_flip.isChecked())}
    planes = _native_planes(graph) if graph is not None else []
    if planes or view.hasClippingPlane():
        first = planes[0] if planes else {"point": None, "normal": None}
        return {"enabled": True, "source": "native", "point": first["point"], "normal": first["normal"],
                "cap": False, "caps": 0, "flip": False, "planes": planes}
    return {"enabled": False, "source": None, "point": None, "normal": None, "cap": False, "caps": 0,
            "flip": False}


def _native_planes(graph: Any) -> list[dict[str, Any]]:
    """BUG-3208: the switched-on stock clip planes at the scene root (the Section Planes dialog puts its X, Y, Z
    and view planes there, untransformed), each in view_section's terms: a point and the normal to the side it
    hides (a clip plane keeps the side its normal points to)."""
    from pivy import coin

    from foamcad.cad.section_cap import view_from_panel

    planes = []
    for index in range(graph.getNumChildren()):
        node = graph.getChild(index)
        if not node.isOfType(coin.SoClipPlane.getClassTypeId()) or not node.on.getValue():
            continue
        plane = node.plane.getValue()
        point, normal = view_from_panel(tuple(plane.getNormal().getValue()), plane.getDistanceFromOrigin())
        planes.append({"point": [round(c, 6) + 0.0 for c in point], "normal": [round(c, 6) + 0.0 for c in normal]})
    return planes


def focus_state(document: Any) -> dict[str, Any]:
    """BUG-2783: face focus on *document* (mode, scope, the focused faces per part), as view_focus sets it."""
    from . import face_focus

    focus = face_focus.state()
    if not focus.active() or focus.doc != document.Name:
        return {"active": False, "mode": None, "scope": None, "faces": [], "parts": []}
    return {"active": True, "mode": focus.mode, "scope": focus.scope,
            "faces": sorted("%s.Face%d" % (name, number) for name, numbers in focus.faces.items()
                            for number in numbers),
            "parts": sorted(focus.faces)}


def _view_set(document: Any, view: Any, args: dict) -> None:
    import FoamApp
    import FoamGui

    from foamcad.agent.view_tools import PROJECTIONS

    from .agent_session import _CAMERAS, _apply_camera

    if "projection" in args and view.getCameraType() != PROJECTIONS[args["projection"]]:
        # BUG-2780: what Std_PerspectiveCamera / Std_OrthographicCamera do (they too change only a different type)
        view.setCameraType(PROJECTIONS[args["projection"]])
        from .ribbon import after_command  # noqa: PLC0415

        after_command()  # BUG-3654: the ribbon's Perspective button shows the new mode
    camera = args.get("camera")
    if camera == "home":
        group = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
        view.viewDefaultOrientation(group.GetString("NewDocumentCameraOrientation", "Top"), 0)
        view.fitAll()
    elif camera in ("dimetric", "trimetric"):
        getattr(view, "view" + camera.title())()
    elif camera is not None:
        getattr(view, _CAMERAS[camera])()
    if "align_to" in args:
        _point, _normal, rotation = _plane(document, args["align_to"])
        view.setCameraOrientation(rotation)
    if args.get("rotate"):
        turned = view.getCameraOrientation().multiply(
            FoamApp.Rotation(FoamApp.Vector(0, 0, 1), -float(args["rotate"])))
        view.setCameraOrientation(turned)
    fit = args.get("fit")
    if fit == "all":
        # BUG-3552: frame the shown objects, not the bounding sphere of every scene node.
        size = view.getSize()
        _apply_camera(view, document, {"view": "current", "fit": True}, size[0] / max(size[1], 1))
    elif fit == "selection":
        if not FoamGui.Selection.getSelection(document.Name):
            raise _error("INVALID_INPUT", "Nothing is selected in the GUI; fit the named objects with "
                                          "fit=objects instead")
        with _Active(document):
            FoamGui.runCommand("Std_ViewFitSelection", 0)
    elif fit == "objects":
        size = view.getSize()
        _apply_camera(view, document, {"view": "current", "fit_target": list(args["objects"]), "fit": True},
                      size[0] / max(size[1], 1))
    if "region" in args:
        _box_zoom(view, args["region"])
    if "zoom" in args:
        factor = float(args["zoom"])
        node = view.getCameraNode()
        if view.getCameraType() == "Orthographic":
            node.height.setValue(node.height.getValue() / factor)
        else:
            distance = node.focalDistance.getValue()
            ahead = view.getCameraOrientation().multVec(FoamApp.Vector(0, 0, -1))
            position = FoamApp.Vector(*node.position.getValue().getValue())
            focus = position + ahead * distance
            moved = focus - ahead * (distance / factor)
            node.position.setValue(moved.x, moved.y, moved.z)
            node.focalDistance.setValue(distance / factor)


def _box_zoom(view: Any, region: list) -> None:
    """BUG-2857 / BUG-2962: Box Zoom by a rectangle, as Std_ViewBoxZoom's drag ends: `boxZoom` on the box.

    `region` is in the view's own pixels from the top-left, the units input_pointer's view points use; the
    viewer works in device pixels."""
    ratio = view.graphicsView().viewport().devicePixelRatioF()
    width, height = (side / ratio for side in view.getSize())
    x0, x1 = sorted((float(region[0]), float(region[2])))
    y0, y1 = sorted((float(region[1]), float(region[3])))
    if x1 <= 0 or y1 <= 0 or x0 >= width or y0 >= height:
        raise _error("INVALID_INPUT", f"region {region} is outside the view ({width:g} x {height:g} pixels, "
                                      "origin top-left)")
    x0, y0, x1, y1 = max(x0, 0.0), max(y0, 0.0), min(x1, width - 1), min(y1, height - 1)
    view.boxZoom(*(int(round(v * ratio)) for v in (x0, y0, x1, y1)))


def _view_named(document: Any, view: Any, args: dict) -> dict:
    """BUG-2779: view_named list / apply on the live view, and read (what save stores) for SessionService."""
    from foamcad.cad import camera_ops

    from . import commands_views

    action = args["action"]
    if action == "read":
        return commands_views.read_view_state(document, view)
    if action == "apply":
        name = " ".join(args["name"].split())
        with _Active(document, restore=False):
            try:
                commands_views.restore_view(name, doc=document, view=view)
            except ValueError as exc:
                raise _error("MISSING_REFERENCE", f"{exc} Saved: {commands_views.view_names(document)}") from None
        return {"name": name, "names": commands_views.view_names(document),
                "view": camera_ops.load_store(document)[name].get("view")}
    return {"names": commands_views.view_names(document),
            "views": {name: {"projection": entry["camera"].get("projection", "perspective"),
                             "view": entry.get("view"), "photo": bool(entry.get("photo"))}
                      for name, entry in camera_ops.load_store(document).items()}}


def _view_turntable(document: Any, view: Any, args: dict) -> dict:
    """BUG-2859: the Turntable dialog's capture: run_turntable, then the optional GIF or video."""
    import os

    from foamcad.agent.view_tools import BACKGROUNDS

    from . import capture, commands_views

    folder = args["directory"]
    if not os.path.isabs(folder) or not os.path.isdir(folder):
        raise _error("INVALID_INPUT", f"directory must be an existing absolute folder; {folder!r} is not")
    background = BACKGROUNDS[args.get("background", "current")]
    size = (int(args.get("width", 1280)), int(args.get("height", 720)))
    with _Active(document, restore=False):
        try:
            frames = commands_views.run_turntable(folder, "turntable", int(args.get("frames", 36)),
                                                  float(args.get("degrees", 360)), size, background, view=view)
        except ValueError as exc:
            raise _error("INVALID_INPUT", str(exc)) from None
    video = args.get("video", "none")
    joined, encoding = None, None
    fps = int(args.get("fps", 24))
    try:
        if video == "gif":
            joined = capture.make_gif(folder, "turntable", len(frames), fps)
        elif video == "mp4":
            encoder = capture.find_encoder()
            if not encoder:
                raise _error("UNSUPPORTED_OPERATION", "No video encoder (ffmpeg) was found, so only the PNG frames "
                                                      "were written; use video gif, or put ffmpeg on the PATH")
            joined, encoding = os.path.join(folder, "turntable.mp4"), "encoding"

            def finished(_movie, error):
                _ENCODING.pop(joined, None)
                _ENCODED[joined] = error or "done"

            # BUG-2190: ffmpeg never runs on the GUI thread; the reply says it is still encoding
            _ENCODING[joined] = capture.start_video(folder, "turntable", len(frames), fps, encoder, finished)
    except (OSError, ValueError) as exc:
        raise _error("INTERNAL_FAILURE", f"The {video} was not written ({exc}); the {len(frames)} frames "
                                         "were") from None
    return {"frames": frames, "count": len(frames), "video": joined, "video_state": encoding,
            "background": background, "width": size[0], "height": size[1]}


#: BUG-2859: the background MP4 encoders view_turntable started (kept alive until they finish) and their results.
_ENCODING: dict = {}
_ENCODED: dict = {}


def _view_style(document: Any, args: dict) -> None:
    import FoamApp
    import FoamGui

    from foamcad.agent.view_tools import STYLES
    from .agent_session import _DRAW_STYLES

    from .scene_fx import rig

    rig.sync_document(document)  # PLAN-028: the view follows the Display > Scene settings the call just set
    if "style" in args:
        with _Active(document, restore=False):
            # Trigger Std_DrawStyle's own action, as the Style button does: it
            # sets the active view and checks that action, so the ribbon and
            # `state` show the mode an agent picked (runCommand checks nothing).
            index = _DRAW_STYLES.index(STYLES[args["style"]])
            FoamGui.Command.get("Std_DrawStyle").getAction()[index].trigger()
    if args.get("random_color"):
        _random_color(document, args)
    if "translucent" in args:
        group = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
        value = group.GetInt("ToggleTransparency", 70) if args["translucent"] else 0
        for obj in _shape_objects(document, args.get("objects")):
            vo = obj.ViewObject
            if "Transparency" in vo.PropertiesList:
                vo.Transparency = value


def _view_overlay(document: Any, view: Any, args: dict) -> None:
    import FoamGui

    if "drawing_screen_mode" in args:
        set_drawing_screen_mode(bool(args["drawing_screen_mode"]))
    if "axes" in args:
        view.setAxisCross(bool(args["axes"]))
    if "bounding_box" in args:
        gui_document = FoamGui.getDocument(document.Name)
        modified = getattr(gui_document, "Modified", True)
        for obj in _shape_objects(document, args.get("objects")):
            if "BoundingBox" in obj.ViewObject.PropertiesList:
                obj.ViewObject.BoundingBox = bool(args["bounding_box"])
        if not modified and getattr(gui_document, "Modified", False):  # M7 D-B068-3: a display aid, not a change
            gui_document.Modified = False
    if "grid" in args:
        from .ribbon import _ensure_grid_command

        with _Active(document, restore=False):
            if not _ensure_grid_command():
                raise _error("UNSUPPORTED_OPERATION", "The Draft grid is not available in this FoamCAD")
            FoamGui.Snapper.setTrackers(update_grid=False)
            if bool(FoamGui.Snapper.grid.Visible) != bool(args["grid"]):
                FoamGui.runCommand("Draft_ToggleGrid", 0)


def _view_regions(document: Any, args: dict) -> list[dict]:
    import FoamApp
    import FoamGui

    from foamcad.agent.view_tools import REGION_MODES
    from . import region_display

    # The controller shows the active document's regions.
    FoamApp.setActiveDocument(document.Name)
    FoamGui.setActiveDocument(document.Name)
    controller = region_display.controller()
    if args.get("restore"):
        result = controller.restore()
        return [{"action": "restore", "applied": result.applied, "message": result.message}]
    results = []
    for key, action in REGION_MODES.items():
        if key not in args:
            continue
        result = controller.set_enabled(action, bool(args[key]))
        results.append({"action": key, "active": result.active, "applied": result.applied,
                        "message": result.message, "objects": result.object_count, "faces": result.face_count})
        if not result.applied:
            raise _error("MISSING_REFERENCE", f"{key}: {result.message}")
    return results


_CLIPPING_NAMES = ("Gui::Dialog::Clipping", "Gui__Dialog__Clipping")


def _clipping_dialogs(window: Any, widgets: Any) -> list:
    """BUG-4365 (reopened): the Section Planes dialogs under *window*. uic names the dialog
    "Gui__Dialog__Clipping" (its class is Gui::Dialog::Clipping), so match the class name or either spelling."""
    if window is None:
        return []
    return [dialog for dialog in window.findChildren(widgets.QDialog)
            if dialog.objectName() in _CLIPPING_NAMES or dialog.metaObject().className() in _CLIPPING_NAMES]


#: The Section Planes dialog puts its four SoClipPlane nodes (X, Y, Z, view) at the root of its own view's scene.
_CLIPPING_PLANES = 4


def close_orphan_clipping() -> int:
    """FoamCAD M7 D-B070-3: close a Section Planes dialog whose 3D view is gone; returns how many closed.

    The stock dialog belongs to the view it was opened in and outlives it: after that document closed, the panel
    stayed with its boxes ticked while nothing was cut, and Section Planes kept showing it instead of a new one.
    A view still holding the dialog's clip planes at its scene root means the dialog still has its view."""
    import FoamApp
    import FoamGui
    from pivy import coin
    from PySide import QtWidgets

    dialogs = _clipping_dialogs(FoamGui.getMainWindow(), QtWidgets)
    if not dialogs:
        return 0
    clip_type = coin.SoClipPlane.getClassTypeId()
    for name in FoamApp.listDocuments():
        for view in FoamGui.getDocument(name).mdiViewsOfType("Gui::View3DInventor"):
            graph = view.getSceneGraph()
            planes = sum(1 for index in range(graph.getNumChildren()) if graph.getChild(index).isOfType(clip_type))
            if planes >= _CLIPPING_PLANES:
                return 0
    for dialog in dialogs:
        dialog.reject()  # the stock reject also deletes its dock
    return len(dialogs)


class _ClippingCloser:
    """Gui document observer for `close_orphan_clipping`, run once the closed document's views are gone."""

    def slotDeletedDocument(self, _view_document):  # noqa: N802 - FoamCAD API
        from PySide import QtCore

        QtCore.QTimer.singleShot(0, _close_orphan_clipping_quietly)


def _close_orphan_clipping_quietly() -> None:
    try:
        close_orphan_clipping()
    except Exception:  # noqa: BLE001 - closing a panel must never break closing a document
        pass


_CLIPPING_CLOSER: list = []


def install_clipping_closer() -> None:  # pragma: no cover - GUI
    if not _CLIPPING_CLOSER:
        import FoamGui

        _CLIPPING_CLOSER.append(_ClippingCloser())
        FoamGui.addDocumentObserver(_CLIPPING_CLOSER[0])


def _drop_native_section(view: Any) -> int:
    """BUG-4365: switch off the stock clip planes at *view*'s scene root (the Section Planes dialog's, which
    section_state reads as source "native"); the dialog's group boxes are unticked too, so it shows them off."""
    import FoamGui
    from pivy import coin
    from PySide import QtWidgets

    graph = view.getSceneGraph() if hasattr(view, "getSceneGraph") else None
    if graph is None:
        return 0
    clip_type = coin.SoClipPlane.getClassTypeId()
    planes = [node for node in (graph.getChild(index) for index in range(graph.getNumChildren()))
              if node.isOfType(clip_type) and node.on.getValue()]
    if not planes:
        return 0
    window = FoamGui.getMainWindow()
    for dialog in _clipping_dialogs(window, QtWidgets):
        for box in dialog.findChildren(QtWidgets.QGroupBox):
            if box.isCheckable():
                box.setChecked(False)
    for node in planes:
        node.on.setValue(False)
    return len(planes)


def _view_section(document: Any, view: Any, args: dict) -> dict | None:
    """BUG-2781: drive the Section View panel (Display › Section View), so the GUI and MCP share one section."""
    import FoamApp

    from foamcad.cad.section_cap import panel_from_view

    from . import panel

    if view.hasClippingPlane():  # a stock clipping plane would clip on top of the panel's
        view.toggleClippingPlane(0)
    if not args["enabled"]:
        dock = _section_dock()
        if dock is not None:
            with _Active(document, restore=False):
                dock._foamcad_enabled.blockSignals(True)
                try:
                    dock._foamcad_enabled.setChecked(False)
                finally:
                    dock._foamcad_enabled.blockSignals(False)
                panel._clear_section(dock)
        _drop_native_section(view)
        return None
    if "at" in args:
        point, normal, _rotation = _plane(document, args["at"])
    else:
        point, normal = FoamApp.Vector(*args["point"]), FoamApp.Vector(*args["normal"])
    normal = FoamApp.Vector(normal).normalize()
    if args.get("flip"):
        normal = -normal
    point = point + normal * float(args.get("offset", 0.0))
    index, axis, offset, flip = panel_from_view(tuple(point), tuple(normal))
    with _Active(document, restore=False):
        dock = panel.show_section_panel()
        widgets = (dock._foamcad_enabled, dock._foamcad_axis, dock._foamcad_offset, dock._foamcad_flip,
                   dock._foamcad_cap)
        for widget in widgets:
            widget.blockSignals(True)
        try:
            panel._drop_section_reference(dock)
            if index is None:
                dock._foamcad_custom = axis
                index = len(panel._AXES)
            dock._foamcad_axis.setCurrentIndex(index)
            dock._foamcad_offset.setValue(panel._from_mm(offset, dock._foamcad_offset_units))
            dock._foamcad_flip.setChecked(flip)
            if "cap" in args:
                dock._foamcad_cap.setChecked(args["cap"])
                dock._foamcad_cap_ticked = args["cap"]  # as the user's own tick (BUG-2404)
            dock._foamcad_enabled.setChecked(True)
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        panel._apply_section(dock)
        panel._section_drag_done(dock)  # the caps now, not after the panel's typing pause
    return {"point": [round(c, 6) for c in point], "normal": [round(c, 6) for c in normal]}


def _view_focus(document: Any, args: dict) -> dict:
    """BUG-2783: Focus on faces / Exit focus (Display › Focus), the commands' own start_focus / exit_focus."""
    from . import commands_focus, face_focus

    if args.get("exit"):
        commands_focus.exit_focus()
        return focus_state(document)
    picks = None
    if "faces" in args:
        picks = []
        for reference in args["faces"]:
            name, _, sub = reference.partition(".")
            obj = _object(document, name)
            try:
                obj.Shape.getElement(sub)
            except Exception:  # noqa: BLE001 - FoamCAD raises a bare exception for a bad index
                raise _error("MISSING_REFERENCE", f"{name!r} has no {sub}") from None
            picks.append((obj.Name, face_focus.face_number(sub)))
    with _Active(document, restore=False):
        ok, message = commands_focus.start_focus(args.get("mode", face_focus.DEFAULT_MODE),
                                                 args.get("scope", face_focus.SCOPE_ALL), picks)
    if not ok:
        raise _error("INVALID_INPUT", f"view_focus: {message}")
    return focus_state(document)


def _selection(document: Any) -> list[str]:
    import FoamGui

    return sorted("%s%s" % (e.ObjectName, ("." + ",".join(e.SubElementNames)) if e.SubElementNames else "")
                  for e in FoamGui.Selection.getSelectionEx(document.Name))


def _view_select(document: Any, args: dict) -> list[str]:
    """BUG-2858 / BUG-2961: Select All, Select visible and Clear, the buttons' own commands. BUG-3253: ``filter``
    sets the status bar's selection filter chip as its menu does (`statusbar.set_selection_filter`)."""
    import FoamGui

    if "filter" in args:
        from .statusbar import set_selection_filter

        set_selection_filter(args["filter"])
    with _Active(document, restore=False):
        if args.get("select") == "none":
            FoamGui.Selection.clearSelection()
        elif args.get("select") == "all":
            FoamGui.runCommand("FoamCAD_SelectAll", 0)
        elif args.get("select") == "visible":
            FoamGui.runCommand("Std_SelectVisibleObjects", 0)
    return _selection(document)


def _random_color(document: Any, args: dict) -> None:
    """BUG-2858: Std_RandomColor on the named objects (default the selection), the selection put back after."""
    import FoamGui

    names = args.get("objects")
    before = [(e.ObjectName, list(e.SubElementNames)) for e in FoamGui.Selection.getSelectionEx(document.Name)]
    with _Active(document, restore=False):
        if names:
            objects = [_object(document, name) for name in names]
            FoamGui.Selection.clearSelection()
            for obj in objects:
                FoamGui.Selection.addSelection(document.Name, obj.Name)
        elif not before:
            raise _error("INVALID_INPUT", "view_style random_color needs objects, or a selection to colour")
        try:
            FoamGui.runCommand("Std_RandomColor", 0)
        finally:
            if names:
                FoamGui.Selection.clearSelection()
                for name, subs in before:
                    for sub in subs or [""]:
                        FoamGui.Selection.addSelection(document.Name, name, sub)


def _scene_read(document: Any, view: Any, args: dict) -> dict:  # pragma: no cover - GUI host
    """PLAN-028: what scene_light add / rig / from_view need from the live view: its direction, up, camera and
    looked-at point, the cached model box (never measured here) and, for a named light, its kind."""
    try:
        from .scene_fx import panels, scene_box as bounds
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from scene_fx import panels, scene_box as bounds  # type: ignore[no-redef]
    from foamcad.scene import objects as so

    out = panels.view_read(view)
    box = bounds.box(document)
    out["scene_box"] = list(box) if box else None
    light = so.find_light(document, args["light"]) if args.get("light") else None
    out["kind"] = str(light.Kind) if light is not None else None
    return out


def apply(document: Any, tool: str, args: dict[str, Any]) -> dict[str, Any]:  # pragma: no cover - GUI host
    """Run one view tool on *document*'s 3D view; returns what changed and the view state after."""
    import FoamGui

    gui_document, view = _view(document)
    modified = gui_document.Modified
    animated = view.isAnimationEnabled()
    view.setAnimationEnabled(False)  # a preset otherwise animates, and the next call reads it mid-turn
    detail: Any = None
    try:
        if tool == "view_set":
            _view_set(document, view, args)
        elif tool == "view_style":
            _view_style(document, args)
        elif tool == "view_overlay":
            _view_overlay(document, view, args)
        elif tool == "view_regions":
            detail = _view_regions(document, args)
        elif tool == "view_section":
            detail = _view_section(document, view, args)
        elif tool == "view_focus":
            detail = _view_focus(document, args)
        elif tool == "view_select":
            detail = _view_select(document, args)
        elif tool == "view_named":
            detail = _view_named(document, view, args)
            if args["action"] == "read":
                return detail
        elif tool == "view_turntable":
            detail = _view_turntable(document, view, args)
        elif tool in ("scene_set", "scene_light") and args.get("action") == "read":
            return _scene_read(document, view, args)
        else:
            raise _error("INVALID_INPUT", f"unknown view tool {tool!r}")
        FoamGui.updateGui()
    finally:
        view.setAnimationEnabled(animated)
        if not args.get("random_color"):  # BUG-4780: random colours are an undo step of the document, not display only
            gui_document.Modified = modified
    return {"applied": args, "detail": detail, "state": state(document)}


__all__ = ["apply", "state"]
