# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica (view and scene graph helpers, modified for FoamCAD)
"""Reaching the 3D views of a document and the parts of their Coin scene graph the effects hook into.

FoamCAD's 3D view (``getSceneGraph()``) is the selection root, a ``SoFCUnifiedSelection``::

    selection root
     +- fill light, environment, hidden anchor, event callback, RootDimensions, EditingRoot
     +- ObjectGroup                  <- the model: every physical view provider's root
     +- view providers that are not physical (datums, origin, annotations)
     +- overlays FoamCAD adds later (manipulator handles, measure lines, section caps ...)

The effects wrap only the **model slot**, the child of the selection root that holds ``ObjectGroup``
(``ObjectGroup`` itself, or the fast-orbit switch ``interaction_lod`` puts around it). Everything
added to the selection root afterwards -- selection on top, editing root, handles, dimension labels,
section caps -- stays outside the shadow group: unshadowed, lit as before, pickable.

Nothing here relies on the active document or view: view providers are attached while documents
load, when another document (or no 3D view) may be active.
"""

from __future__ import annotations

VIEW_TYPE = "Gui::View3DInventor"
OBJECT_GROUP = "ObjectGroup"
#: interaction_lod's switch around ObjectGroup (PLAN-015 M4).
LOD_OUTER = "FoamCADInteractionLodOuter"
#: the dynamic grid's node in ObjectGroup (``grid_view.NODE_NAME``): a helper, not the model.
GRID_VIEW = "FoamCADGridView"
#: a section's filled cut face (``section_cap.cap_node``), drawn unclipped ahead of its clip plane.
SECTION_CAP = "FoamCADSectionCap"


#: BUG-4050: Python document observers never get slotFinishRestoreDocument (NEW-1, fix-Q e25373d71f), so a
#: created document is looked at again while it is being read, every RESTORE_RETRY_MS, at most RESTORE_TRIES times
RESTORE_RETRY_MS, RESTORE_TRIES = 100, 600


def when_read(name: str, fn, tries: int = 0, later=None, documents=None) -> None:
    """Call ``fn(doc)`` once document ``name`` is no longer being read from its file (at once for a new one).

    For an observer's ``slotCreatedDocument``: it stands in for the restore-finished slot Python never receives.
    ``later(ms, callback)`` and ``documents()`` default to QTimer.singleShot and FoamApp.listDocuments."""
    if documents is None:
        import FoamApp  # noqa: PLC0415

        documents = FoamApp.listDocuments
    if later is None:
        from PySide import QtCore  # noqa: PLC0415

        later = QtCore.QTimer.singleShot
    doc = documents().get(name)
    if doc is None:
        return
    if bool(getattr(doc, "Restoring", False)):
        if tries < RESTORE_TRIES:
            later(RESTORE_RETRY_MS, lambda: when_read(name, fn, tries + 1, later, documents))
        return
    fn(doc)


def coin():
    from pivy import coin as _coin  # noqa: PLC0415 - GUI only

    return _coin


#: method name -> the module-level sensor callback that calls it (one per name, never one per sensor)
_WEAK_CALLS: dict = {}


def _weak_call(name: str):
    call = _WEAK_CALLS.get(name)
    if call is None:
        def call(owner_ref, sensor):
            owner = owner_ref()
            if owner is not None:
                getattr(owner, name)(None, sensor)

        call = _WEAK_CALLS[name] = call
    return call


def weak_sensor(kind: str, method, module=None):
    """A Coin sensor (``kind``: "SoNodeSensor", "SoFieldSensor" ...) that calls ``method(None, sensor)`` without
    keeping its object alive (BUG-4455).

    pivy keeps a sensor's callback and data for the life of the process, even after the sensor is deleted, so a
    bound method handed to it pinned its object and everything that object holds (a view's gizmo layer with its
    Coin nodes and images, a navigation watcher with its timer) once per 3D view. The callback here is one shared
    function per method name and the data a plain weak reference to the object: what pivy keeps per sensor is that
    one small reference (a WeakMethod would leave five objects: itself, its closure, two cells and a reference)."""
    import weakref  # noqa: PLC0415

    return getattr(module or coin(), kind)(_weak_call(method.__name__), weakref.ref(method.__self__))


def views_of(doc) -> list:
    """Every 3D view showing ``doc``."""
    try:
        import FoamGui  # noqa: PLC0415

        gdoc = FoamGui.getDocument(doc.Name)
        return list(gdoc.mdiViewsOfType(VIEW_TYPE)) if gdoc is not None else []
    except Exception:  # noqa: BLE001 - closed document, no GUI
        return []


def new_node(type_name: str, keep: bool = False):
    """A Coin node made from its type name (pivy has no class for the shadow nodes), or None if unknown.

    The Python object does not own a reference: the node lives while some group holds it. ``keep=True`` refs
    it (never freed) for a node that has to survive leaving the graph."""
    c = coin()
    node_type = c.SoType.fromName(type_name)
    if node_type.isBad() or not node_type.canCreateInstance():
        return None
    node = node_type.createInstance()
    if node is not None and keep:
        node.ref()
    return node


def type_known(type_name: str) -> bool:
    c = coin()
    node_type = c.SoType.fromName(type_name)
    return not node_type.isBad() and node_type.canCreateInstance()


def set_field(node, name: str, value) -> bool:
    """Set a field by name with Coin's text syntax; works on nodes pivy has no class for."""
    found = node.getField(name)
    return bool(found is not None and found.set(str(value)))


def field_text(node, name: str) -> str | None:
    found = node.getField(name)
    if found is None:
        return None
    value = found.get()
    return value.getString() if hasattr(value, "getString") else str(value)


def set_float(node, name: str, value: float) -> None:
    """Set a float field by name without touching it (a redraw) when unchanged."""
    current = field_text(node, name)
    if current is None:
        return
    try:
        if abs(float(current) - float(value)) < 1e-6:
            return
    except ValueError:
        pass
    node.getField(name).set(repr(float(value)))


def set_bool(node, name: str, value: bool) -> None:
    current = field_text(node, name)
    if current is None or current.upper() in (("TRUE", "1") if value else ("FALSE", "0")):
        return
    node.getField(name).set("TRUE" if value else "FALSE")


def set_vec3(node, name: str, value) -> None:
    current = field_text(node, name)
    if current is None:
        return
    wanted = "%g %g %g" % tuple(value)
    try:
        if all(abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(b)))
               for a, b in zip(current.split(), wanted.split())):
            return
    except ValueError:
        pass
    node.getField(name).set(wanted)


def type_name(node) -> str:
    return node.getTypeId().getName().getString()


def name_of(node) -> str:
    return node.getName().getString()


def find_child(group, name: str):
    """Direct child of ``group`` with the node name ``name``, or None."""
    for i in range(group.getNumChildren()):
        child = group.getChild(i)
        if name_of(child) == name:
            return child
    return None


def node_address(node) -> int:
    """The C++ address of a Coin node: tells whether two wrappers are the same node."""
    if node is None:
        return 0
    try:
        return int(node.this)
    except Exception:  # noqa: BLE001 - not a SWIG wrapper
        return id(node)


def same_node(a, b) -> bool:
    return node_address(a) == node_address(b)


def set_children(group, nodes, current=None) -> bool:
    """Make ``nodes`` the children of ``group``; leaves the graph alone (no redraw) if they already are.

    ``current`` (BUG-4468): the addresses of ``group``'s children as the caller last set them, for a private group only
    the caller changes; it saves reading every child back through pivy (about 90 us a call)."""
    if current is None:
        current = [node_address(group.getChild(i)) for i in range(group.getNumChildren())]
    if len(current) == len(nodes) and all(a == node_address(b) for a, b in zip(current, nodes)):
        return False
    for node in nodes:  # keep alive the ones only this group held
        node.ref()
    group.removeAllChildren()
    for node in nodes:
        group.addChild(node)
        node.unref()
    return True


def skip_bounding_group():
    """A group "fit all" and bounding-box queries ignore."""
    node = new_node("SoSkipBoundingGroup")
    if node is None:
        return coin().SoGroup()
    set_field(node, "mode", "EXCLUDE_BBOX")
    return node


def viewport_size(view) -> tuple[int, int]:
    """The view's viewport in device pixels."""
    try:
        size = view.getViewer().getSoRenderManager().getViewportRegion().getViewportSizePixels()
        return int(size[0]), int(size[1])
    except Exception:  # noqa: BLE001 - older bindings
        w, h = view.getSize()
        return int(w), int(h)


def parent_of(root, node):
    """The group holding ``node`` below ``root`` (every switch child searched), or None."""
    c = coin()
    search = c.SoSearchAction()
    search.setNode(node)
    search.setInterest(c.SoSearchAction.FIRST)
    search.setSearchingAll(True)
    search.apply(root)
    path = search.getPath()
    if path is None or path.getLength() < 2:
        return None
    return path.getNodeFromTail(1)


def object_group(root):
    """The viewer's ``ObjectGroup`` below the selection root ``root`` (wherever a wrapper put it), or None."""
    c = coin()
    search = c.SoSearchAction()
    search.setName(c.SbName(OBJECT_GROUP))
    search.setInterest(c.SoSearchAction.FIRST)
    search.setSearchingAll(True)
    search.apply(root)
    path = search.getPath()
    return path.getTail() if path is not None else None


class SceneParts:
    """The selection root of a view and its model slot (see the module docstring)."""

    def __init__(self, view, wrapper_name: str = ""):
        self.view = view
        self.root = view.getSceneGraph()
        self.objects = object_group(self.root) if self.root is not None else None
        self.wrapper = None  # our shadow group, when it is in place
        self.slot = None     # the selection root's child that holds ObjectGroup (or our wrapper)
        if self.objects is None:
            return
        for i in range(self.root.getNumChildren()):
            child = self.root.getChild(i)
            if wrapper_name and name_of(child) == wrapper_name:
                self.wrapper, self.slot = child, child
                return
            if same_node(child, self.objects) or name_of(child) == LOD_OUTER:
                self.slot = child
                return

    def valid(self) -> bool:
        return self.root is not None and self.objects is not None and self.slot is not None

    def slot_index(self) -> int:
        return self.root.findChild(self.slot) if self.slot is not None else -1


# ----------------------------------------------------------------- the section
def section_nodes(parts: SceneParts) -> tuple:
    """BUG-4710: ``(clip planes, caps)`` of the section shown in the view, in scene order.

    A section is a clip plane switched on in the selection root ahead of the model (the Section View panel's
    manipulator, the stock Section Planes, the view's own clipping plane) with its caps ahead of it. The effects
    draw the model again off screen: the ambient-occlusion depth pass is clipped as the view is (it is drawn under
    the view's own state) but has no caps, and the shadow pass is not clipped at all. The rig hands the caps to the
    depth pass and lets the shadow pass step aside."""
    clips, caps = [], []
    if not parts.valid():
        return clips, caps
    clip_type = coin().SoClipPlane.getClassTypeId()
    for i in range(parts.slot_index()):
        node = parts.root.getChild(i)
        if name_of(node) == SECTION_CAP:
            caps.append(node)
        elif node.isOfType(clip_type) and node.on.getValue():
            clips.append(node)
    return clips, caps


def into_kept_side(clips, step: float) -> tuple:
    """``step`` along the normal of each of ``clips``: a clip plane keeps the side its normal points to."""
    x = y = z = 0.0
    for clip in clips:
        normal = clip.plane.getValue().getNormal().getValue()
        x, y, z = x + normal[0] * step, y + normal[1] * step, z + normal[2] * step
    return (x, y, z)


# ----------------------------------------------------------------- the model
def _skipped_roots(doc, skip_transparent: bool) -> set:
    """Addresses of the view provider roots kept out of the off-screen passes: our lights and grids (they are
    helpers, not the model) and, for ambient occlusion, objects shown see-through."""
    from foamcad.scene import fx  # noqa: PLC0415

    skipped = set()
    try:
        objects = list(doc.Objects) if doc is not None else []
    except ReferenceError:
        return skipped
    for obj in objects:
        helper = fx.is_scene_object(obj)
        if helper or (skip_transparent and _see_through(obj)):
            try:
                skipped.add(node_address(obj.ViewObject.RootNode))
            except Exception:  # noqa: BLE001 - no view object
                pass
    return skipped


def _shows_faces(obj, vo) -> bool:
    """``obj`` draws faces, the only thing its Transparency acts on (a wire or a sketch never darkens anything)."""
    if getattr(vo, "DisplayMode", "") in ("Wireframe", "Points"):
        return False
    try:
        if obj.isDerivedFrom("Sketcher::SketchObject"):
            return False
    except Exception:  # noqa: BLE001
        pass
    shape = getattr(obj, "Shape", None)
    if shape is None:
        return True
    try:
        return (not shape.isNull()) and len(shape.Faces) > 0
    except Exception:  # noqa: BLE001
        return True


def _see_through(obj, depth: int = 0) -> bool:
    try:
        vo = obj.ViewObject
        if vo is None or not vo.Visibility:
            return False
        if getattr(vo, "Transparency", 0) > 0 and _shows_faces(obj, vo):
            return True
    except Exception:  # noqa: BLE001
        return False
    group = getattr(obj, "Group", None)
    if depth < 8 and isinstance(group, (list, tuple)):  # BUG-4696: an imported DXF object's Group is a number
        return any(_see_through(child, depth + 1) for child in group)
    return False


def object_roots(parts: SceneParts) -> list:
    """``(node, address, name)`` of every child of ``ObjectGroup``, each read once.

    BUG-4468: a pivy ``getChild`` costs about 90 us; reading each child three times per pass, two passes and a
    read-back per sync, held the GUI thread about 300 ms per scene sync on the pavilion (2910 calls)."""
    if parts.objects is None:
        return []
    group = parts.objects
    out = []
    for i in range(group.getNumChildren()):
        node = group.getChild(i)
        out.append((node, node_address(node), name_of(node)))
    return out


def geometry_nodes(parts: SceneParts, doc, skip_transparent: bool = False, keep_grid: bool = False,
                   roots=None) -> list:
    """The view provider roots in ``ObjectGroup``: what the model is made of (helpers left out).

    The dynamic grid's node (``FoamCADGridView``, put at the end of ``ObjectGroup`` so it receives shadows) is a
    helper too: it casts no shadow. ``keep_grid`` keeps it for the ambient-occlusion pass, where the upstream
    product draws it so the model darkens the grid it stands on (parity row AO10). ``roots``: an
    ``object_roots(parts)`` the caller already read (one read serves several passes)."""
    if parts.objects is None:
        return []
    skipped = _skipped_roots(doc, skip_transparent)
    if roots is None:
        roots = object_roots(parts)
    return [node for node, address, name in roots
            if address not in skipped and (keep_grid or name != GRID_VIEW)]


def scene_bound_box(parts: SceneParts, doc):
    """(xmin, ymin, zmin, xmax, ymax, zmax) of the model on screen, or None for an empty scene."""
    c = coin()
    w, h = viewport_size(parts.view)
    region = c.SbViewportRegion(max(w, 1), max(h, 1))
    total = c.SbBox3f()
    for node in geometry_nodes(parts, doc):
        action = c.SoGetBoundingBoxAction(region)
        action.apply(node)
        box = action.getBoundingBox()
        if not box.isEmpty():
            total.extendBy(box)
    if total.isEmpty():
        return None
    lo, hi = total.getMin(), total.getMax()
    values = (lo[0], lo[1], lo[2], hi[0], hi[1], hi[2])
    if any(abs(v) > 1e7 or v != v for v in values):
        return None
    return values
