# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica (dynamic grid view, modified for FoamCAD)
"""The dynamic grids in the 3D views (PLAN-028 A5): the document's FoamCADGrid objects, drawn.

The grid objects (``foamcad.scene.objects``, written by ``CAD.SCENE.GRID.SET``) have no view provider; this module
puts one node, ``FoamCADGridView``, at the end of each view's ``ObjectGroup``: inside the model slot, so the
real-time shadows of the display effects fall on its ground plane. It is a switch -- off while a sketch is in edit
(parity row GR18) -- holding one separator per grid (several grids per document, GR25). The switch itself is never
replaced, so the AO pass that draws it (AO10) always sees the current grids. It cannot be picked, and it stays in
the view's bounding box (the camera's clipping planes come from it: a grid left out was cut off).

Each grid sits at its Placement (GR02, moved and turned). ``Dynamic`` keeps it at the lowest point of what the
view shows: visible bodies, sketches and datums (hidden through their folder, Part or Body too), Parts, Bodies and
Links taken where they really are. That is the Scene display's one cached scene box (``scene_box``: the GUI thread
gathers the shape handles, a worker measures their boxes); when a new box lands the GUI thread moves one
transform. Where a dynamic grid sits is view state, never written to the document (upstream writes the
Placement; FoamCAD keeps the document unchanged while the model moves).
"""

from __future__ import annotations

import os

import FoamApp

from foamcad.scene import grid as g
from foamcad.scene import model as m
from foamcad.scene import objects as so

from . import scene_box

NODE_NAME = "FoamCADGridView"
ITEM_PREFIX = "FoamCADGridItem_"  # + the grid's Name (``NEW_KEY`` for a grid the panel previews before Done)
NEW_KEY = "_new"
UPDATE_DELAY_MS = 60
VIEW_TYPE = "Gui::View3DInventor"
SKETCH_TYPE = "Sketcher::SketchObject"
#: properties of other objects whose change never moves the bottom of the scene
IGNORED_PROPERTIES = ("Label", "Label2", "ExpressionEngine", "Proxy", "_GroupTouched")
#: BUG-4297: how often a save that took the grid out is checked for having ended without FinishSave
SAVE_POLL_MS = 100

_pending: set = set()
#: "saving": document Name -> [(group, node)] a save of the document's own file took out of its views
_state = {"bridge": None, "timer": None, "app": None, "gui": None, "saving": {}}
_boxes: dict = {}  # document -> scene box last measured (GUI checks read it through `state`)
_grid_docs: set = set()  # documents whose grid is drawn: only their changes are followed
_preview: dict = {}  # document -> (grid Name or NEW_KEY, {key: value}) the grid panel shows before Done
_sketching = [False]  # a sketch is in edit: every grid is hidden (GR18)


def coin():
    from pivy import coin as _coin  # noqa: PLC0415 - GUI only

    return _coin


def _views(doc) -> list:
    try:
        import FoamGui  # noqa: PLC0415

        gdoc = FoamGui.getDocument(doc.Name)
        return list(gdoc.mdiViewsOfType(VIEW_TYPE)) if gdoc is not None else []
    except Exception:  # noqa: BLE001 - closed document
        return []


def _object_group(view):
    c = coin()
    root = view.getSceneGraph()
    search = c.SoSearchAction()
    search.setName(c.SbName("ObjectGroup"))
    search.setInterest(c.SoSearchAction.FIRST)
    search.setSearchingAll(True)
    search.apply(root)
    path = search.getPath()
    return path.getTail() if path is not None else None


def _child(group, name):
    for i in range(group.getNumChildren()):
        child = group.getChild(i)
        if child.getName().getString() == name:
            return child
    return None


def _named(node, name):
    node.setName(name)
    return node


# ------------------------------------------------------------------ the nodes
def _fit_group(c):
    """D-B063-1: the grid's ground and lines in a skip-bounding group left in INCLUDE_BBOX: the clipping planes
    still see them, while View3DInventorViewer::viewAll (Zoom Extents) switches every such group to EXCLUDE_BBOX
    for its fit, so the fit frames the model, not the grid."""
    from .nodes import new_node, set_field  # noqa: PLC0415

    node = new_node("SoSkipBoundingGroup")
    if node is None:
        return _named(c.SoGroup(), NODE_NAME + "Fit")
    set_field(node, "mode", "INCLUDE_BBOX")
    return _named(node, NODE_NAME + "Fit")


def _color(value, default):
    try:
        return tuple(float(c) for c in tuple(value)[:3])
    except (TypeError, ValueError):
        return default


def build(fields: dict, key: str = NEW_KEY):
    """One grid's node for the field values ``fields`` ({key: value}, ``foamcad.scene.model.GRID_FIELDS``);
    ``key`` is the grid's Name."""
    c = coin()
    steps, spacing, limited = g.extent(fields.get("size", 100.0), fields.get("spacing", 10.0))
    if limited:
        FoamApp.Console.PrintWarning("[FoamCAD] grid limited to %d lines a side: increase Spacing\n" % g.MAX_LINES)
    half = steps * spacing
    style = fields.get("style", "Grid")
    root = _named(c.SoSeparator(), ITEM_PREFIX + key)
    pick = _named(c.SoPickStyle(), NODE_NAME + "Pick")
    pick.style = c.SoPickStyle.UNPICKABLE  # a visual aid: never picked instead of the model
    root.addChild(pick)
    root.addChild(_named(c.SoTransform(), NODE_NAME + "Place"))
    # ground plane: lit (it shows the shadows), pushed back a little so the lines do not z-fight with it
    ground_switch = _named(c.SoSwitch(), NODE_NAME + "GroundSwitch")
    ground_switch.whichChild = c.SO_SWITCH_ALL if fields.get("ground_plane") else c.SO_SWITCH_NONE
    ground = c.SoSeparator()
    offset = c.SoPolygonOffset()
    offset.factor, offset.units = 2.0, 2.0
    hints = c.SoShapeHints()
    hints.vertexOrdering = c.SoShapeHints.COUNTERCLOCKWISE
    hints.shapeType = c.SoShapeHints.UNKNOWN_SHAPE_TYPE  # lit from both sides
    material = c.SoMaterial()
    material.diffuseColor = _color(fields.get("ground_color"), (0.85, 0.85, 0.85))
    normal = c.SoNormal()
    normal.vector.setValue(0, 0, 1)
    binding = c.SoNormalBinding()
    binding.value = c.SoNormalBinding.OVERALL
    outline = g.ground_outline(half, style)
    coords = c.SoCoordinate3()
    coords.point.setValues(0, len(outline), outline)
    face = _named(c.SoFaceSet(), NODE_NAME + "Ground")
    face.numVertices.setValue(len(outline))
    for node in (offset, hints, material, normal, binding, coords, face):
        ground.addChild(node)
    ground_switch.addChild(ground)
    fit = _fit_group(c)
    fit.addChild(ground_switch)
    root.addChild(fit)
    lines = c.SoSeparator()
    light_model = c.SoLightModel()
    light_model.model = c.SoLightModel.BASE_COLOR  # the lines keep their colour whatever the lighting
    lines.addChild(light_model)
    no_shadow = _no_shadow(c)
    if no_shadow is not None:  # lines cast no shadow on the ground
        lines.addChild(no_shadow)
    color = c.SoBaseColor()
    color.rgb.setValue(*_color(fields.get("color"), (0.5, 0.5, 0.5)))
    lines.addChild(color)
    if style == "Compass rose":
        _add_rose(c, lines, half)
    else:
        points, counts = g.square_lines(steps, spacing)
        if points:
            grid_coords = c.SoCoordinate3()
            grid_coords.point.setValues(0, len(points), points)
            grid_lines = _named(c.SoLineSet(), NODE_NAME + "Lines")
            grid_lines.numVertices.setValues(0, len(counts), counts)
            lines.addChild(grid_coords)
            lines.addChild(grid_lines)
        width = c.SoDrawStyle()
        width.lineWidth = 2
        lines.addChild(width)
        for rgb, ends in g.axes(half):
            axis_color = c.SoBaseColor()
            axis_color.rgb.setValue(*rgb)
            axis_coords = c.SoCoordinate3()
            axis_coords.point.setValues(0, 2, list(ends))
            axis_line = c.SoLineSet()
            axis_line.numVertices.setValue(2)
            for node in (axis_color, axis_coords, axis_line):
                lines.addChild(node)
    fit.addChild(lines)
    info = _named(c.SoInfo(), NODE_NAME + "Info")
    info.string = _geometry_key(fields)
    root.insertChild(info, 0)
    return root


def _no_shadow(c):
    shadow_style = c.SoType.fromName("SoShadowStyle")
    if shadow_style.isBad() or not shadow_style.canCreateInstance():
        return None
    node = shadow_style.createInstance()
    node.getField("style").set("NO_SHADOWING")
    return node


def _add_rose(c, lines, half: float) -> None:
    """The compass rose as upstream (GR15, GR16): a dashed circle, four solid ticks, and N E S W in dark grey that
    are never hidden by the ground, never in the depth (nor in the AO pass) and keep their colour under the
    shadows (an empty shader program and NO_SHADOWING, as for the sun's gizmo). Upstream draws the letters as
    label images; here they are Coin text (no picture files)."""
    dash = c.SoDrawStyle()
    dash.lineWidth = g.ROSE_DASH_WIDTH
    dash.linePattern = g.ROSE_DASH
    lines.addChild(dash)
    circle = g.rose_circle(half)
    coords = c.SoCoordinate3()
    coords.point.setValues(0, len(circle), circle)
    ring = _named(c.SoLineSet(), NODE_NAME + "Lines")
    ring.numVertices.setValue(len(circle))
    lines.addChild(coords)
    lines.addChild(ring)
    ticks = c.SoSeparator()
    solid = c.SoDrawStyle()
    solid.lineWidth = 2.0
    ticks.addChild(solid)
    ends = [p for tick in g.rose_ticks(half) for p in tick]
    tick_coords = c.SoCoordinate3()
    tick_coords.point.setValues(0, len(ends), ends)
    tick_lines = _named(c.SoLineSet(), NODE_NAME + "Ticks")
    tick_lines.numVertices.setValues(0, 4, [2, 2, 2, 2])
    ticks.addChild(tick_coords)
    ticks.addChild(tick_lines)
    lines.addChild(ticks)
    letters = _named(c.SoSeparator(), NODE_NAME + "Letters")
    letters.addChild(c.SoShaderProgram())
    no_shadow = _no_shadow(c)
    if no_shadow is not None:
        letters.addChild(no_shadow)
    depth = c.SoDepthBuffer()
    depth.test = False
    depth.write = False
    letters.addChild(depth)
    ink = c.SoBaseColor()
    ink.rgb.setValue(*g.LETTER_RGB)
    letters.addChild(ink)
    font = c.SoFont()
    font.name = "Sans:Bold"
    font.size = g.LETTER_SIZE
    letters.addChild(font)
    for letter, at in g.rose_letters(half):
        label = c.SoSeparator()
        move = c.SoTranslation()
        move.translation.setValue(*at)
        text = c.SoText2()
        text.string = letter
        text.justification = c.SoText2.CENTER
        label.addChild(move)
        label.addChild(text)
        letters.addChild(label)
    lines.addChild(letters)


def _geometry_key(fields: dict) -> str:
    keys = ("size", "spacing", "style", "color", "ground_plane", "ground_color")
    return repr([fields.get(k) for k in keys])


def _place(root, xyz, quaternion=(0.0, 0.0, 0.0, 1.0)) -> None:
    place = _child(root, NODE_NAME + "Place")
    current = tuple(place.translation.getValue())
    if max(abs(a - b) for a, b in zip(current, xyz)) > 1e-9 * max(1.0, *map(abs, xyz)):
        place.translation.setValue(*xyz)
    turn = tuple(place.rotation.getValue().getValue())
    if max(abs(a - b) for a, b in zip(turn, quaternion)) > 1e-12:
        place.rotation.setValue(*quaternion)


def _fields(grid) -> dict:
    return so.read_fields(grid, m.GRID_FIELDS)


def _container(group, create: bool):
    """The view's one grid switch in ``ObjectGroup`` (made, last, when ``create``)."""
    node = _child(group, NODE_NAME)
    if node is None and create:
        c = coin()
        node = _named(c.SoSwitch(), NODE_NAME)
        node.whichChild = c.SO_SWITCH_NONE if _sketching[0] else c.SO_SWITCH_ALL
        group.addChild(node)  # last: after every body's root
    return node


def _items(container) -> dict:
    """{grid key: its separator} in ``container``, in drawing order."""
    out = {}
    for i in range(container.getNumChildren()):
        name = container.getChild(i).getName().getString()
        if name.startswith(ITEM_PREFIX):
            out[name[len(ITEM_PREFIX):]] = container.getChild(i)
    return out


def _remove_from(view) -> None:
    group = _object_group(view)
    node = _child(group, NODE_NAME) if group is not None else None
    if node is not None:
        group.removeChild(node)


def _wanted(doc) -> dict:
    """{grid key: field values} of what ``doc``'s views show: its visible grids, the panel's preview on top."""
    out = {}
    for grid in so.grids_of(doc):
        if getattr(grid, "Visibility", True):
            out[grid.Name] = _fields(grid)
    shown = _preview.get(doc.Name)
    if shown is not None:
        key, fields = shown
        out[key] = fields
    return out


def where(fields: dict, box):
    """((x, y, z), quaternion) of one grid: its Placement, the dynamic height from ``box`` (``grid.position``)."""
    placement = fields.get("placement")
    base, turn = placement if placement is not None else (None, (0.0, 0.0, 0.0, 1.0))
    at = g.position(box, bool(fields.get("dynamic")), float(fields.get("z_offset", 0.0)),
                    bool(fields.get("center_on_scene")), base)
    return at, tuple(float(q) for q in turn)


def update_document(doc) -> None:
    """Draw ``doc``'s grids in each of its views, then (dynamic) move them under what the views show."""
    try:
        wanted = _wanted(doc)
    except ReferenceError:
        return
    views = _views(doc)
    if not wanted:
        for view in views:
            _remove_from(view)
        _boxes.pop(doc.Name, None)
        _grid_docs.discard(doc.Name)
        return
    _grid_docs.add(doc.Name)
    placed: dict = {}  # grid key -> its separator in each view
    for view in views:
        group = _object_group(view)
        if group is None:
            continue
        container = _container(group, True)
        for key, node in _items(container).items():
            stale = key not in wanted or (_child(node, NODE_NAME + "Info").string.getValue().getString()
                                          != _geometry_key(wanted[key]))
            if stale:
                container.removeChild(node)
        have = _items(container)
        for key, fields in wanted.items():
            node = have.get(key)
            if node is None:
                node = build(fields, key)
                container.addChild(node)
            placed.setdefault(key, []).append(node)
    box = None
    if any(bool(f.get("dynamic")) for f in wanted.values()):
        if not scene_box.measured(doc):
            scene_box.ensure(doc)  # the dynamic ones are placed when the box lands (``_box_landed``)
        else:
            box = scene_box.box(doc)
            _boxes[doc.Name] = box
    for key, fields in wanted.items():
        dynamic = bool(fields.get("dynamic"))
        if dynamic and not scene_box.measured(doc):
            continue
        at, turn = where(fields, box if dynamic else None)
        for node in placed.get(key, ()):
            _place(node, at, turn)


def preview(doc, fields: dict, grid=None) -> None:
    """Show ``fields`` ({key: value}, every GRID_FIELDS key) for the grid named ``grid`` (None: a new one) in
    ``doc``'s views until `end_preview`."""
    _preview[doc.Name] = (grid or NEW_KEY, dict(fields))
    update_document(doc)


def end_preview(doc) -> None:
    if _preview.pop(doc.Name, None) is not None:
        update_document(doc)


def _letters(node) -> str:
    """The compass letters drawn in ``node`` ('' for a square grid)."""
    c = coin()
    search = c.SoSearchAction()
    search.setType(c.SoText2.getClassTypeId())
    search.setInterest(c.SoSearchAction.ALL)
    search.setSearchingAll(True)
    search.apply(node)
    paths = search.getPaths()
    out = []
    for i in range(paths.getLength()):
        value = paths[i].getTail().string[0]
        out.append(value.getString() if hasattr(value, "getString") else str(value))
    return "".join(out)


def state(doc) -> dict:
    """What the first view shows of ``doc``'s grids (GUI checks and the MCP state): ``at`` and ``ground_plane`` of
    the first grid (as before several grids), and every grid under ``grids``."""
    c = coin()
    for view in _views(doc):
        group = _object_group(view)
        container = _child(group, NODE_NAME) if group is not None else None
        items = _items(container) if container is not None else {}
        if not items:
            return {"shown": False, "grids": {}}
        grids = {}
        for key, node in items.items():
            place = _child(node, NODE_NAME + "Place")
            grids[key] = {
                "at": tuple(place.translation.getValue().getValue()),
                "rotation": tuple(place.rotation.getValue().getValue()),
                "ground_plane": _child(_child(node, NODE_NAME + "Fit"), NODE_NAME + "GroundSwitch").whichChild.getValue() == c.SO_SWITCH_ALL,
                "pickable": _child(node, NODE_NAME + "Pick").style.getValue() != c.SoPickStyle.UNPICKABLE,
                "letters": _letters(node)}
        first = grids[next(iter(items))]
        hidden = container.whichChild.getValue() == c.SO_SWITCH_NONE
        return {"shown": not hidden, "sketch_hidden": hidden, "at": first["at"],
                "ground_plane": first["ground_plane"], "box": _boxes.get(doc.Name), "grids": grids}
    return {"shown": False, "grids": {}}


def set_sketching(on: bool) -> None:
    """GR18: every grid off while a sketch is in edit (upstream ``edit_switch``), back on after."""
    _sketching[0] = bool(on)
    c = coin()
    for doc in FoamApp.listDocuments().values():
        for view in _views(doc):
            group = _object_group(view)
            container = _child(group, NODE_NAME) if group is not None else None
            if container is not None:
                container.whichChild = c.SO_SWITCH_NONE if _sketching[0] else c.SO_SWITCH_ALL


# ------------------------------------------------------------------ hooks
def _run_pending() -> None:
    names = list(_pending)
    _pending.clear()
    documents = FoamApp.listDocuments()
    for name in names:
        doc = documents.get(name)
        if doc is not None:
            try:
                update_document(doc)
            except Exception as error:  # noqa: BLE001
                FoamApp.Console.PrintWarning("[FoamCAD] grid update failed: %s\n" % error)


def schedule(doc) -> None:
    """Update ``doc``'s grid shortly; many calls in a row cost one update; safe from any thread."""
    if doc is None:
        return
    try:
        _pending.add(doc.Name)
    except ReferenceError:
        return
    if _state["bridge"] is None:
        import FoamGui  # noqa: PLC0415

        try:
            from PySide import QtCore
        except ImportError:  # pragma: no cover
            from PySide6 import QtCore  # type: ignore[no-redef]

        class Bridge(QtCore.QObject):
            wake = QtCore.Signal()

        bridge = Bridge(FoamGui.getMainWindow())
        timer = QtCore.QTimer(bridge)
        timer.setSingleShot(True)
        timer.setInterval(UPDATE_DELAY_MS)
        timer.timeout.connect(_run_pending)
        bridge.wake.connect(timer.start)  # restarting it debounces; queued from a recompute thread
        _state["bridge"], _state["timer"] = bridge, timer
    _state["bridge"].wake.emit()


def _has_grid(doc) -> bool:
    try:
        return doc.Name in _grid_docs
    except Exception:  # noqa: BLE001 - deleted meanwhile
        return False


class _SceneObserver:
    """Whatever may change the extent of the scene, or the grid itself, re-places the grid."""

    def _touch(self, obj):
        # BUG-4555: called for every changed property of every object (a transaction commit, a document restore
        # of thousands of objects), on the GUI thread: only set lookups and the Name prefix before the debounced
        # schedule; scene_type alone built the object's PropertiesList on each call
        try:
            doc = obj.Document
            if _has_grid(doc) or (m.is_scene_object(obj) and m.scene_type(obj) == m.TYPE_GRID):
                schedule(doc)
        except Exception:  # noqa: BLE001 - deleted meanwhile
            pass

    def slotCreatedObject(self, obj):  # noqa: N802 - FoamCAD API
        self._touch(obj)

    def slotDeletedObject(self, obj):  # noqa: N802
        self._touch(obj)

    def slotChangedObject(self, obj, prop):  # noqa: N802
        if prop not in IGNORED_PROPERTIES:
            self._touch(obj)

    def slotRecomputedDocument(self, doc):  # noqa: N802
        if _has_grid(doc):
            schedule(doc)

    def slotUndoDocument(self, doc):  # noqa: N802
        schedule(doc)

    def slotRedoDocument(self, doc):  # noqa: N802
        schedule(doc)

    def slotCreatedDocument(self, doc):  # noqa: N802 - BUG-4050: no restore-finished slot reaches Python
        from PySide import QtCore

        from . import nodes

        name = doc.Name
        QtCore.QTimer.singleShot(0, lambda: nodes.when_read(name, schedule))

    def slotDeletedDocument(self, doc):  # noqa: N802
        for table in (_boxes, _preview):
            table.pop(getattr(doc, "Name", ""), None)
        _grid_docs.discard(getattr(doc, "Name", ""))

    # the thumbnail saved in the file is a picture of the view: no grid in it
    def slotStartSaveDocument(self, doc, filename):  # noqa: N802
        # BUG-4297: only a save of the document's own file (Save, Save As). A recovery checkpoint, preview or
        # replica copy writes elsewhere, and its StartSave may never get a FinishSave: an aborted sliced
        # save-copy (Document.stepSaveCopy) and a worker checkpoint (save_driver, beginExternalSave) end without
        # one, and the grid stayed out of the view until another document was opened.
        if not _own_file(doc, filename):
            return
        name = doc.Name
        first = name not in _state["saving"]
        hidden = _state["saving"].setdefault(name, [])  # a nested save keeps what the first one took out
        for view in _views(doc):
            group = _object_group(view)
            node = _child(group, NODE_NAME) if group is not None else None
            if node is not None:
                node.ref()
                group.removeChild(node)
                hidden.append((group, node))
        if first:
            _later(0, lambda: _restore_if_save_ended(name))

    def slotFinishSaveDocument(self, doc, _filename):  # noqa: N802
        _restore(doc.Name)


class _SketchEdit:
    """GR18: a Gui document observer -- a sketch in edit hides the grids, the end of the edit shows them."""

    def slotInEdit(self, vobj):  # noqa: N802 - FoamCAD API
        try:
            if vobj.Object.isDerivedFrom(SKETCH_TYPE):
                set_sketching(True)
        except Exception:  # noqa: BLE001
            pass

    def slotResetEdit(self, _vobj):  # noqa: N802
        if _sketching[0]:
            set_sketching(False)


def _later(ms, fn) -> None:
    from PySide import QtCore  # noqa: PLC0415 - GUI only

    QtCore.QTimer.singleShot(ms, fn)


def _own_file(doc, filename) -> bool:
    """True when ``filename`` is ``doc``'s own file: the save whose thumbnail must not show the grid."""
    own = getattr(doc, "FileName", "") or ""
    if not own or not filename:
        return False
    return os.path.normcase(os.path.abspath(own)) == os.path.normcase(os.path.abspath(filename))


def _restore(name, put_back: bool = True) -> None:
    """Put back the grid switches a save of document ``name`` took out of its views."""
    for group, node in _state["saving"].pop(name, ()):
        try:
            if put_back and _child(group, NODE_NAME) is None:  # an update meanwhile may have drawn a new one
                group.addChild(node)
        finally:
            node.unref()


def _restore_if_save_ended(name) -> None:
    """BUG-4297: a save that took the grid out and is over without its FinishSave (a sliced save-copy aborted
    by an edit, a worker save that fell back or was dropped) puts it back; one still writing (a save-copy
    session open: the thumbnail is made in one of its slices) is checked again shortly."""
    if name not in _state["saving"]:
        return  # FinishSave came
    doc = FoamApp.listDocuments().get(name)
    if doc is None:
        _restore(name, put_back=False)
        return
    try:
        writing = bool(doc.isSavingCopy())
    except Exception:  # noqa: BLE001 - no save-copy session API: a stock save is synchronous
        writing = False
    if writing:
        _later(SAVE_POLL_MS, lambda: _restore_if_save_ended(name))
        return
    FoamApp.Console.PrintLog("[FoamCAD] grid: no FinishSave yet for the save of %s and no save-copy session "
                             "open; grid shown again (BUG-4297)\n" % name)
    _restore(name)


def _box_landed(name) -> None:
    """A new scene box of ``name`` landed (``scene_box``): a drawn grid moves to its lowest point."""
    if name in _grid_docs:
        schedule(FoamApp.listDocuments().get(name))


def install() -> None:
    """Watch the documents from start-up, so a saved grid shows on open without opening any panel."""
    if _state["app"] is not None:
        return
    import FoamGui  # noqa: PLC0415

    _state["app"] = _SceneObserver()
    FoamApp.addDocumentObserver(_state["app"])
    _state["gui"] = _SketchEdit()
    FoamGui.addDocumentObserver(_state["gui"])
    scene_box._LISTENERS.append(_box_landed)
    for doc in FoamApp.listDocuments().values():
        schedule(doc)
