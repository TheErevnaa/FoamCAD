# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Camera options panel (View tab), Render Camera Image and the Match Photo Camera tool.

Camera: type the exact camera (eye, target, up, projection, field of view or lens, view height or
model-to-pixel scale, image size, fit, a stored camera to start from, a reference photo) -- a field for every
``CAD.CAMERA.SET`` key (BUG-2749); every edit applies to the 3D view live, Esc / closing the panel puts the
user's camera back, and Done stores the camera on the document with ``CAD.CAMERA.SET`` (one undo step) -- the
same record ``view_capture`` and ``CAD.CAMERA.RENDER`` read, so a capture from here and one an agent asks for
agree. The preview is built by ``camera_ops.camera_for_set``, the function the operation itself uses.

Render Camera Image: a panel with every ``CAD.CAMERA.RENDER`` key (BUG-2751): camera, PNG path, size, scale,
scale bar, fit, objects, tessellation tolerance.

Match Photo Camera: lay a photo over the view with an opacity slider, give pairs "model point <-> where it
is in the photo", and Solve fits the camera (position, orientation, field of view) with ``CAD.CAMERA.SOLVE``;
the view then shows the model from the photo's camera.

The pure parts (reading a panel's values into camera/render/solve params) are ``camera_params``,
``source_values``, ``render_params``, ``solve_params`` and ``photo_pairs``; the rest needs a GUI session.
"""

from __future__ import annotations

import os

from foamcad.cad import camera as cam
from foamcad.cad.number_text import read_list
from foamcad.cad.units import deg, mm as length_mm

try:
    from . import camera_view
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import camera_view  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


# -- pure ---------------------------------------------------------------------------------------------------


#: "Start from" when no stored camera is chosen: the fields describe the view the panel opened on.
THIS_VIEW = "(this view)"
FIT_CHOICES = ("No", "Visible objects", "Listed objects")
SCALE_BAR_CHOICES = ("Off", "Automatic", "Length")


def object_names(text) -> list[str]:
    """Object names typed as 'Box, Cylinder' or 'Box Cylinder'."""
    return [name for name in str(text or "").replace(",", " ").split() if name]


def camera_params(values: dict, mm=lambda v: float(v)) -> dict:
    """CAD.CAMERA.SET params from the Camera panel `values` (`mm` turns a length entry into millimetres).

    Every key of the operation has a field (BUG-2749). A scale of 0 keeps the field of view / view height as
    typed; a focal length of 0 keeps the field of view; an orthographic camera sends the typed view height, not
    the height of the view the panel opened on. "Start from" (this view), fit "No" and an empty photo send nothing.
    The panel's name never reaches `Camera.from_dict` (BUG-2750): the operation and the preview both go through
    `camera_ops.camera_for_set`, which reads only the camera fields.
    """
    params = {"name": str(values["name"]).strip() or "Camera",
              "eye": [mm(values["eye_x"]), mm(values["eye_y"]), mm(values["eye_z"])],
              "target": [mm(values["target_x"]), mm(values["target_y"]), mm(values["target_z"])],
              "up": [float(values["up_x"]), float(values["up_y"]), float(values["up_z"])],
              "projection": str(values["projection"]).lower(),
              "sensor_height": length_mm(mm(values["sensor_height"])),  # BUG-2300: lengths carry their unit
              "width": int(values["width"]), "height": int(values["height"])}
    source = str(values.get("from") or THIS_VIEW)
    if source != THIS_VIEW:
        params["from"] = source
    scale = float(values["scale"])
    if params["projection"] == "perspective":
        focal = mm(values["focal_length"])
        if focal > 0:
            params["focal_length"] = length_mm(focal)
        else:
            params["fov"] = deg(float(values["fov"]))  # BUG-2300: an angle carries its unit (Contract A.3)
    elif scale <= 0:
        params["ortho_height"] = length_mm(mm(values["ortho_height"]))
    if scale > 0:
        params["scale"] = scale
    fit = str(values.get("fit") or FIT_CHOICES[0])
    if fit == FIT_CHOICES[1]:
        params["fit"] = True
    elif fit == FIT_CHOICES[2]:
        names = object_names(values.get("fit_objects"))
        if not names:
            raise ValueError(tr("Fit: list the objects to frame in Fit objects, or choose Visible objects"))
        params["fit"] = names
    photo = str(values.get("photo") or "").strip()
    if photo:
        params["photo"] = {"file": photo, "opacity": int(values.get("photo_opacity", 50)) / 100.0}
    return params


def wire_camera(data: dict) -> cam.Camera:
    """The camera of a wire form (`Camera.to_dict`, a stored camera, a CAD.CAMERA.SOLVE artifact)."""
    # The wire form carries both fov and focal_length (and scale): the camera is the fov / view height.
    return cam.Camera.from_dict({k: v for k, v in data.items() if k not in ("focal_length", "scale")})


def source_values(stored: dict) -> dict:
    """The panel values that show the stored camera `stored` (its wire form), for "Start from"."""
    camera = wire_camera(stored)
    out = {"projection": camera.projection.capitalize(), "width": camera.width, "height": camera.height,
           "sensor_height": camera.sensor_height, "focal_length": 0.0, "scale": 0.0}
    for key, vector in (("eye", camera.eye), ("target", camera.target), ("up", camera.up)):
        out.update({"%s_%s" % (key, axis): float(value) for axis, value in zip("xyz", vector)})
    if camera.projection == "perspective":
        out["fov"] = camera.fov
    else:
        out["ortho_height"] = camera.ortho_height
    return out


def render_choices(names) -> list:
    """BUG-4625: the Render panel's cameras: the stored ones (Save View keeps its named views there too), then the
    3D view's own camera, so a picture can be drawn with no stored camera at all."""
    return [*names, THIS_VIEW]


def render_params(values: dict, mm=lambda v: float(v), this_view=None) -> dict:
    """CAD.CAMERA.RENDER params from the Render Camera Image panel `values` (BUG-2751: every key).

    0 for width, height, scale or tolerance keeps the camera's own (or the automatic) value; empty objects draws
    every visible object. Camera `THIS_VIEW` sends `this_view()`, the 3D view's camera as an inline camera
    (BUG-4625). Raises ValueError naming what is wrong.
    """
    path = str(values.get("path") or "").strip()
    if not path:
        raise ValueError(tr("Give the PNG file to write"))
    if not path.lower().endswith(".png"):
        path += ".png"
    if not os.path.isabs(path):
        raise ValueError(tr("The PNG file needs a full path, e.g. C:\\Pictures\\view.png"))
    params = {"camera": str(values["camera"]), "path": path}
    if params["camera"] == THIS_VIEW:
        if this_view is None:
            raise ValueError(tr("Open a 3D view to draw from it, or choose a stored camera"))
        params["camera"] = this_view()
    for key in ("width", "height"):
        if int(values[key]) > 0:
            params[key] = int(values[key])
    if float(values["scale"]) > 0:
        params["scale"] = float(values["scale"])
    if values.get("fit"):
        params["fit"] = True
    names = object_names(values.get("objects"))
    if names:
        params["objects"] = names
    bar = str(values.get("scale_bar") or SCALE_BAR_CHOICES[0])
    if bar == SCALE_BAR_CHOICES[1]:
        params["scale_bar"] = True
    elif bar == SCALE_BAR_CHOICES[2]:
        length = mm(values["scale_bar_length"])
        if not length > 0:
            raise ValueError(tr("Scale bar length must be more than 0"))
        params["scale_bar"] = length_mm(length)
    tolerance = mm(values["tolerance"])
    if tolerance > 0:
        params["tolerance"] = length_mm(tolerance)
    return params


def pairs_needed(fov) -> int:
    """D-B063-7: point/pixel pairs CAD.CAMERA.SOLVE needs: 4 with a known field of view, 6 when it is solved too."""
    return 4 if fov and float(fov) > 0 else 6


def solve_params(values: dict, pairs, photo_path: str, mm=lambda v: float(v)) -> dict:
    """CAD.CAMERA.SOLVE params from the Match Photo panel `values` and the (point, pixel) `pairs`."""
    params = {"name": str(values["name"]).strip() or "Photo camera",
              "points": [list(point) for point, _pixel in pairs],
              "pixels": [list(pixel) for _point, pixel in pairs],
              "photo": {"file": photo_path, "opacity": values["opacity"] / 100.0},
              "sensor_height": length_mm(mm(values["sensor_height"])),  # BUG-2856
              "tolerance": float(values["tolerance"])}
    if values["fov"] > 0:
        params["fov"] = deg(float(values["fov"]))  # BUG-2300
    return params


def photo_pairs(text: str) -> tuple[list[list[float]], list[list[float]]]:
    """Points and pixels from lines 'x y z px py' (commas or spaces); raises ValueError naming the bad line."""
    points, pixels = [], []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            fields = read_list(line, 5)
        except ValueError as exc:
            raise ValueError(tr("line {number}: numbers only").format(number=number) + f" ({kernel_words(exc)})") from None
        if len(fields) != 5:
            raise ValueError(tr("line {number}: need 5 numbers 'x y z px py', got {count}").format(
                                 number=number, count=len(fields)))
        points.append(fields[:3])
        pixels.append(fields[3:])
    return points, pixels


def format_pair(point, pixel) -> str:
    return "%.6g %.6g %.6g  %.1f %.1f" % (*point, *pixel)


# -- Camera panel ---------------------------------------------------------------------------------------------


def camera_panel(command, document):  # pragma: no cover - GUI
    """Open the Camera panel on the active 3D view."""
    import FoamGui
    from types import SimpleNamespace

    from foamcad.cad.units import to_mm

    from foamcad.cad import camera_ops

    from .commands import invoke, when_done
    from .options_host import OptionField, _event_filter, _set_raw, show_options

    view = FoamGui.ActiveDocument.ActiveView
    try:
        width, height = view.getSize()
    except Exception:  # noqa: BLE001
        width, height = 1280, 960
    original = view.getCamera()
    start = camera_view.read_exact(view, max(int(width), 1), max(int(height), 1))
    aspect = start.width / start.height
    stored = camera_ops.load_store(document)
    # The height the view shows at its target: switching a perspective view to orthographic keeps its framing.
    view_height = start.height / start.scale_at_target
    keep = {"remember": False}  # BUG-2739: these describe one view, never the next one
    fields = (
        OptionField("name", "Name", "text", "Camera", **keep,
                    help="Stored on the document; capture it with view_capture camera=<name>"),
        OptionField("from", "Start from", "choice", THIS_VIEW, (THIS_VIEW, *sorted(stored)), **keep,
                    help="Fill the fields from a stored camera; Done stores it under Name with your changes"),
        OptionField("projection", "Projection", "choice", start.projection.capitalize(),
                    ("Perspective", "Orthographic"), **keep),
        OptionField("eye_x", "Eye X", default=start.eye[0], help="Camera position, world coordinates", **keep),
        OptionField("eye_y", "Eye Y", default=start.eye[1], **keep),
        OptionField("eye_z", "Eye Z", default=start.eye[2], **keep),
        OptionField("target_x", "Target X", default=start.target[0], help="The point looked at", **keep),
        OptionField("target_y", "Target Y", default=start.target[1], **keep),
        OptionField("target_z", "Target Z", default=start.target[2], **keep),
        OptionField("up_x", "Up X", "number", start.up[0], minimum=-1.0e6, **keep,
                    help="The world direction that is up in the image (not along the view)"),
        OptionField("up_y", "Up Y", "number", start.up[1], minimum=-1.0e6, **keep),
        OptionField("up_z", "Up Z", "number", start.up[2], minimum=-1.0e6, **keep),
        OptionField("fov", "Field of view (deg)", "number", start.fov, minimum=0.1, maximum=170.0, **keep,
                    help="Vertical field of view (perspective)"),
        OptionField("ortho_height", "View height (orthographic)", "length", view_height, minimum=0.0, **keep,
                    help="Model height shown across the image (orthographic); a scale above 0 replaces it"),
        OptionField("scale", "Scale (px/mm)", "number", 0.0, minimum=0.0, maximum=1.0e6, **keep,
                    help="Pixels per model mm at the target; 0 keeps the field of view / view height as typed"),
        OptionField("width", "Image width (px)", "int", start.width, minimum=1, maximum=16384, **keep),
        OptionField("height", "Image height (px)", "int", start.height, minimum=1, maximum=16384, **keep),
        OptionField("focal_length", "Focal length", "length", 0.0, minimum=0.0, group="Lens", **keep,
                    help="Lens focal length on the sensor below (perspective); 0 uses the field of view"),
        OptionField("sensor_height", "Sensor height", "length", start.sensor_height, minimum=0.001, group="Lens",
                    help="Sensor height the focal length refers to (24 mm: full frame)"),
        OptionField("fit", "Fit", "choice", FIT_CHOICES[0], FIT_CHOICES, group="Framing", **keep,
                    help="Move/zoom along the view direction so the visible (or listed) objects fill the image"),
        OptionField("fit_objects", "Fit objects", "text", "", group="Framing", **keep,
                    help="Object names for Listed objects, separated by commas"),
        OptionField("photo", "Reference photo", "path", "", group="Photo", path_mode="open", folder_key="image",
                    filters="Images (*.png *.jpg *.jpeg *.bmp);;All files (*)", **keep,
                    help="A photo this camera matches; stored with the camera"),
        OptionField("photo_opacity", "Photo opacity (%)", "int", 50, minimum=0, maximum=100, group="Photo",
                    help="How strongly the photo covers the model view"),
    )
    by_name = {field.name: field for field in fields}
    state = {"from": THIS_VIEW, "dock": None}
    this_view = {**source_values(start.to_dict()), "fov": start.fov, "ortho_height": view_height}

    def fill(values):
        """Show a stored camera (or this view again) in the fields when "Start from" changes."""
        state["from"] = values["from"]
        shown = this_view if values["from"] == THIS_VIEW else source_values(stored[values["from"]]["camera"])
        widgets = state["dock"]._foamcad_fields
        for key, value in shown.items():
            field = by_name[key]
            raw = (float(value), "mm") if field.kind == "length" else (
                (float(value), None) if field.kind == "number" else value)
            _set_raw(field, widgets[key], raw)

    def bounds(names):
        return camera_ops.scene_bounds(document, names)

    def show(values):
        if values["from"] != state["from"] and state["dock"] is not None:
            fill(values)  # the filled fields ask for their own preview
            return SimpleNamespace(status="COMMITTED", succeeded=True, needs_review=False, artifacts=(),
                                   message=tr("Fields show %s.") % tr(values["from"]))
        try:
            camera = camera_ops.camera_for_set(camera_params(values, to_mm), stored, bounds)
        except Exception as exc:  # noqa: BLE001 - CameraError, GeometryError, ValueError: refused with the reason
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                   artifacts=())
        camera_view.apply_exact(view, camera, aspect)
        return SimpleNamespace(status="COMMITTED", succeeded=True, needs_review=False, artifacts=(),
                               message=tr("%.4g px/mm at the target; nothing is stored until Done.")
                                       % camera.scale_at_target)

    done = [False]
    settled = [None]  # BUG-3225: the values on screen with nothing pending (as opened, or as last stored)

    def apply(values):
        params = camera_params(values, to_mm)
        done[0] = True
        result = invoke(command.operation_id, **params)
        when_done(result, lambda ended: settled.__setitem__(0, dict(values))  # Keep tool open: stored values
                  if getattr(ended, "succeeded", False) else None)  # are no longer an edit
        return result

    from .sketch_fillet import anything_in_edit  # noqa: PLC0415

    dock = show_options(command.__class__.__name__, "Camera", fields, apply, preview=show, allow_edit=anything_in_edit(),
                        instructions=tr("Edits move the 3D view live. Done stores the camera on the document; "
                                     "Esc or closing puts your view back. Undo after Done removes the stored "
                                     "camera; the view stays as it is."),  # M7 D-B062-2
                        prompt=tr("Edit the camera; Done stores it, Esc puts your view back."))
    if dock is None:
        return None
    state["dock"] = dock
    settled[0] = dock._foamcad_values()
    # BUG-3225 (D9 C14): the panel stays open and armed after Done; only a typed edit holds the document against
    # an agent's change (agent_session.panel_holds_document), so MCP CAD.CAMERA.SET works beside an idle panel.
    dock._foamcad_pending_edit = lambda: dock._foamcad_values() != settled[0]
    from PySide import QtCore

    def on_close(watched, event):
        if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide) and not done[0]:
            view.setCamera(original)
        return False

    dock._foamcad_camera_restore = _event_filter(on_close, dock)
    dock.installEventFilter(dock._foamcad_camera_restore)
    return dock


# -- Render Camera Image -------------------------------------------------------------------------------------------


def render_panel(command, document, names):  # pragma: no cover - GUI
    """Open the Render Camera Image panel over the stored cameras `names` (BUG-2751: every RENDER key)."""
    from types import SimpleNamespace

    from foamcad.cad.units import to_mm

    from .commands import invoke
    from .options_host import OptionField, dialog_folder, remember_folder, show_options

    import FoamGui

    from foamcad.cad import camera_ops

    names = render_choices(names)
    # M7 D-B063-9: the document's folder before the user folder, so the field does not show the account name
    folder = dialog_folder("image", os.path.dirname(getattr(document, "FileName", "") or "") or os.path.expanduser("~"))
    keep = {"remember": False}

    def this_view():
        view = FoamGui.ActiveDocument.ActiveView if FoamGui.ActiveDocument is not None else None
        if view is None or not hasattr(view, "getCameraNode"):
            raise ValueError(tr("Open a 3D view to draw from it, or choose a stored camera"))
        try:
            width, height = view.getSize()
        except Exception:  # noqa: BLE001
            width, height = 1280, 960
        return camera_ops.stored_form(camera_view.read_exact(view, max(int(width), 1), max(int(height), 1)))

    first = "view" if names[0] == THIS_VIEW else names[0]
    fields = (
        OptionField("camera", "Camera", "choice", names[0], tuple(names), **keep,
                    help="A stored camera or saved view to draw from, or (this view): the 3D view's camera now"),
        OptionField("path", "PNG file", "path", os.path.join(folder, first + ".png"), path_mode="save",
                    filters="PNG image (*.png)", folder_key="image", required=True, **keep,
                    help="The picture to write"),
        OptionField("width", "Image width (px, 0 = camera)", "int", 0, minimum=0, maximum=16384,
                    help="0 keeps the camera's image width"),
        OptionField("height", "Image height (px, 0 = camera)", "int", 0, minimum=0, maximum=16384,
                    help="0 keeps the camera's image height"),
        OptionField("scale", "Scale (px/mm, 0 = camera)", "number", 0.0, minimum=0.0, maximum=1.0e6,
                    help="Pixels per model mm at the target; 0 keeps the camera's"),
        OptionField("fit", "Fit objects in view", "bool", False,
                    help="Move/zoom along the view direction so the drawn objects fill the image"),
        OptionField("objects", "Objects", "text", "", **keep,
                    help="Object names to draw, separated by commas; empty draws every visible object"),
        OptionField("scale_bar", "Scale bar", "choice", SCALE_BAR_CHOICES[0], SCALE_BAR_CHOICES, group="Annotate",
                    help="Draw a scale bar: an automatic round length, or the length below"),
        OptionField("scale_bar_length", "Scale bar length", "length", 10.0, minimum=0.0, group="Annotate"),
        OptionField("tolerance", "Tessellation tolerance (0 = automatic)", "length", 0.0, minimum=0.0,
                    group="Annotate", help="Chord error of the drawn facets; 0 picks one from the camera scale"),
    )

    def preview(values):
        try:
            params = render_params(values, to_mm, this_view)
        except ValueError as exc:
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message=str(exc),
                                   artifacts=())
        return SimpleNamespace(status="COMMITTED", succeeded=True, needs_review=False, artifacts=(),
                               # The file name only: a whole path does not wrap and widened the panel past the
                               # dock, scrolling the labels out of sight.
                               message=tr("Done writes %s from camera %s.") % (os.path.basename(params["path"]),
                                                                              values["camera"]))

    def apply(values):
        params = render_params(values, to_mm, this_view)
        remember_folder("image", params["path"])
        return invoke(command.operation_id, **params)

    from .sketch_fillet import anything_in_edit  # noqa: PLC0415

    return show_options(command.__class__.__name__, "Render Camera Image", fields, apply, preview=preview,
                        allow_edit=anything_in_edit(),
                        instructions=tr("Choose a stored camera, a saved view or (this view), and the PNG to write; 0 "
                                     "keeps the camera's own size and scale. Done writes the picture (the model is "
                                     "not changed)."),
                        prompt=tr("Choose the camera and the PNG file, then Done."))


# -- Match Photo Camera -----------------------------------------------------------------------------------------


def match_photo_panel(command, document, photo_path):  # pragma: no cover - GUI
    """Open the Match Photo Camera panel for the photo at `photo_path`."""
    import FoamGui
    from types import SimpleNamespace

    from PySide import QtCore, QtGui, QtWidgets

    from foamcad.cad.units import to_mm

    from .commands import invoke
    from .options_host import OptionField, _event_filter, show_options

    view = FoamGui.ActiveDocument.ActiveView
    original = view.getCamera()
    pixmap = QtGui.QPixmap(photo_path)
    if pixmap.isNull():
        raise OSError(f"cannot read the photo {photo_path}")
    # D-B063-6: the photo is a child of the GL viewport itself (as the in-canvas value box is); as a child of the
    # graphics view it lay under the viewport and was never seen. The viewport blends it over the 3D picture. It lets
    # the mouse through, so a model point is still picked in the view; the click after a pick is taken from the
    # viewport as the photo pixel (``photo_click``).
    graphics = view.graphicsView() if hasattr(view, "graphicsView") else None
    host = graphics.viewport() if graphics is not None else FoamGui.getMainWindow()
    overlay = QtWidgets.QLabel(host)
    overlay.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
    overlay.setScaledContents(True)
    overlay.setGeometry(host.rect())
    overlay.setObjectName("FoamCADMatchPhotoOverlay")
    overlay.show()
    overlay.raise_()
    state = {"opacity": 0.5}

    def paint():
        faded = QtGui.QPixmap(pixmap.size())
        faded.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(faded)
        painter.setOpacity(state["opacity"])
        painter.drawPixmap(0, 0, pixmap)
        painter.setOpacity(1.0)
        painter.setPen(QtGui.QPen(QtGui.QColor(255, 120, 0), 3))
        for _point, pixel in state["pairs"] if "pairs" in state else ():
            painter.drawEllipse(int(pixel[0]) - 6, int(pixel[1]) - 6, 12, 12)
        painter.end()
        overlay.setPixmap(faded)

    state["pairs"] = []
    paint()

    def on_click(event):
        """A click on the photo records the pixel for the model point picked in the 3D view; True when it did."""
        pick = FoamGui.Selection.getSelectionEx()
        points = [p for sel in pick for p in getattr(sel, "PickedPoints", ())]
        if not points:
            return False
        scale_x = pixmap.width() / max(overlay.width(), 1)
        scale_y = pixmap.height() / max(overlay.height(), 1)
        pixel = (event.pos().x() * scale_x, event.pos().y() * scale_y)
        state["pairs"].append((tuple(points[-1]), pixel))
        FoamGui.Selection.clearSelection()
        paint()
        dock._foamcad_pairs.setPlainText("\n".join(format_pair(*pair) for pair in state["pairs"]))
        dock._foamcad_request_preview()  # D-B063-4: the panel line counts the pairs (it was set only at the start)
        return True

    def photo_click(watched, event):
        kind = event.type()
        if kind == QtCore.QEvent.Resize:
            overlay.setGeometry(host.rect())
        elif kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
            return on_click(event)  # with no model point picked the click goes on to the view and picks one
        return False

    fields = (
        OptionField("name", "Name", "text", "Photo camera"),
        OptionField("opacity", "Photo opacity (%)", "int", 50, minimum=0, maximum=100,
                    help="How strongly the photo covers the model view"),
        OptionField("fov", "Known FOV (deg, 0 = solve)", "number", 0.0, minimum=0.0, maximum=170.0,
                    help="With 0 the field of view is solved too (needs 6 non-coplanar pairs; else 4)"),
        OptionField("tolerance", "Max error (px)", "number", 3.0, minimum=0.1, maximum=500.0),
        OptionField("sensor_height", "Sensor height", "length", cam.DEFAULT_SENSOR_HEIGHT, minimum=0.001,
                    help="The camera's sensor height: the solved focal length refers to it (24 mm: full frame)"),
    )

    def apply(values):
        def done(result):   # 2D.2: on the GUI thread once its worker ends
            for artifact in getattr(result, "artifacts", ()):
                if artifact.kind == "camera":
                    # W7-X32 (BUG-2301): the artifact's camera is the wire form (fov and focal_length, scale),
                    # which from_dict refuses as over-specified: the solved camera was never applied, and
                    # closing the panel put the user's camera back.
                    camera = wire_camera(artifact.payload["camera"])
                    aspect = view.getSize()[0] / max(view.getSize()[1], 1)
                    camera_view.apply_exact(view, camera, aspect)
                    state["solved"] = True

        needed = pairs_needed(values["fov"])
        if len(state["pairs"]) < needed:  # D-B063-7: say what to do, not the op's raw parameter check
            return SimpleNamespace(status="FAILED", succeeded=False, needs_review=False, artifacts=(),
                                   message=tr("Add at least {needed} point/pixel pairs (now {count}).").format(
                                       needed=needed, count=len(state["pairs"])))
        return invoke(command.operation_id, then=done, **solve_params(values, state["pairs"], photo_path, to_mm))

    def preview(values):
        state["opacity"] = values["opacity"] / 100.0
        paint()
        return SimpleNamespace(status="COMMITTED", succeeded=True, needs_review=False, artifacts=(),
                               message=tr("%d point/pixel pairs. Pick a model point in the 3D view, then click the "
                                       "same spot in the photo.") % len(state["pairs"]))

    # W7-X32 (BUG-2301): the model points are picked in the view while the panel is open, so the live selection is
    # this tool's input, not a new target: without ``follows_selection`` a pick left selected made Done answer
    # "Still targeting ..." and solve nothing.
    from .sketch_fillet import anything_in_edit  # noqa: PLC0415

    dock = show_options(command.__class__.__name__, "Match Photo Camera", fields, apply, preview=preview,
                        allow_edit=anything_in_edit(),
                        instructions=tr("1. Click a model point in the view. 2. Click the same place on the photo. "
                                     "Repeat for 4+ pairs, then Done solves the camera."),
                        prompt=tr("Click a model point, then the same place on the photo; repeat."),
                        follows_selection=True)
    if dock is None:
        overlay.deleteLater()
        return None
    pairs = QtWidgets.QPlainTextEdit()
    pairs.setReadOnly(True)
    pairs.setMaximumHeight(90)
    pairs.setObjectName("FoamCADMatchPhotoPairs")
    pairs.setPlaceholderText(tr("x y z  px py"))
    dock._foamcad_pairs = pairs
    layout = dock.widget().layout() if dock.widget() is not None else None
    if layout is not None:
        layout.addWidget(pairs)

    def on_close(watched, event):
        if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide):
            overlay.deleteLater()
            if not state.get("solved"):
                view.setCamera(original)
        return False

    dock._foamcad_matchphoto_finish = _event_filter(on_close, dock)
    dock.installEventFilter(dock._foamcad_matchphoto_finish)
    dock._foamcad_matchphoto_click = _event_filter(photo_click, overlay)  # goes with the overlay
    host.installEventFilter(dock._foamcad_matchphoto_click)
    return dock
