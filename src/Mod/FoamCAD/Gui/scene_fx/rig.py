# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica (view rig and effect pauses, modified for FoamCAD)
"""Keeps every 3D view of a document in line with its lights and effect settings (PLAN-028 A3).

``sync_document`` is idempotent: it reads what the document holds now (``FoamCADScene`` effect fields,
``FoamCADLight`` objects) and what each 3D view holds now, and fixes the difference. It runs again a
moment after anything that may matter changed (the package's one document observer, ``Gui/scene_fx/__init__.py``,
calls ``schedule_sync`` on object created / deleted / changed, undo, redo, document restored, view activated, and
when the cached scene box lands), so there is no bookkeeping to get out of step. The effects are
view state only: nothing here writes the document (that is ``CAD.SCENE.*``).

This module owns the Coin light nodes of every ``FoamCADLight`` (``lights``) and the one light budget
(``fx.light_budget``); the light gizmos and the light card (``light_display``) write those nodes during a drag.

What it keeps in each view's selection root (see ``nodes``)::

    selection root
     +- ... fill light, environment, EditingRoot ...
     +- [FoamCADSceneLights]   lights that cast no shadow, just before the model
     +- [FoamCADShadows]       SoShadowGroup, only while shadows are on
     |    +- FoamCADShadowLights (the casting lights)
     |    +- SoSeeThroughInGroup (BUG-5043)
     |    +- the model slot    (ObjectGroup, or interaction_lod's switch around it)
     +- [FoamCADCatcher]       only while the shadow catcher is on
     +- [FoamCADAO]            only while ambient occlusion is on
     +- overlays FoamCAD adds later: unshadowed, not darkened, pickable

Shadows step aside while a sketch is in edit (Coin's shadow pass is unsafe with the nodes edit modes
add and remove), as the upstream effect pauses did.

A section view (BUG-4710): a clip plane ahead of the model does not reach what the effects draw off screen.
Coin's shadow shader leaves the view's clip planes out (never on an AMD GPU, elsewhere unless the plane was
there when the shadow group was first searched) and its shadow maps are never clipped, so the hidden half was
drawn and kept casting: shadows step aside in a view while it has a section (the lights stay, as plain
lights). The ambient-occlusion depth pass is drawn under the view's own state, so it is clipped as the view is,
but it held the model alone: the cut solid was open in it and the occlusion of its inside showed on the cut
face. It now draws the section's caps too (``mirrors_of``).
"""

from __future__ import annotations

from foamcad.scene import fx

from . import ambient_occlusion, lights, navigation, nodes, scene_box, shadow_catcher, shadows

LIGHTS_NAME = "FoamCADSceneLights"
SYNC_DELAY_MS = 30
WATCH_INTERVAL_MS = 400

_PENDING: set = set()
_HOOKS: dict = {}
_WARNED: set = set()
#: document name -> names of the lights left out of the budget in some view at the last sync
_DROPPED: dict = {}
#: id(view) -> caster scene (model, transparency off) and AO scene (model without see-through objects)
_MIRRORS: dict = {}


def _console(kind: str, text: str) -> None:
    try:
        import FoamApp  # noqa: PLC0415

        getattr(FoamApp.Console, "Print" + kind)("[FoamCAD] " + text + "\n")
    except Exception:  # noqa: BLE001 - no console in a test
        pass


def warn_once(key: str, text: str) -> None:
    if key not in _WARNED:
        _WARNED.add(key)
        _console("Warning", text)


def _user_warning_once(key: str, text: str, message: bool = False) -> None:
    """A status-bar warning (and its Report view line), once per ``key``. With *message*, a plain status-bar
    message: FoamCAD M7 D-B070-2, a warning pops a notification over the window that swallows the next click
    under it (the Clipping panel's Close button), and a section turning shadows off is no fault."""
    if key in _WARNED:
        return
    _WARNED.add(key)
    try:
        from ..i18n import tr  # noqa: PLC0415
        from ..statusbar import user_message, user_warning  # noqa: PLC0415

        (user_message if message else user_warning)("[FoamCAD] " + tr(text) + "\n")
    except Exception:  # noqa: BLE001 - a notice must never break the display
        _console("Message" if message else "Warning", text)


def _status_note_once(key: str, text: str) -> None:
    """D-B025-7: a scene hint for the status bar and the Notices history, once per ``key``; its Report view line
    goes to the developer channel, which raises no notification bubble over the 3D view."""
    if key in _WARNED:
        return
    _WARNED.add(key)
    _console("DeveloperWarning", text)
    try:
        from ..i18n import tr  # noqa: PLC0415
        from ..statusbar import notify  # noqa: PLC0415

        notify("[FoamCAD] " + tr(text), "warning")
    except Exception:  # noqa: BLE001 - a notice must never break the display
        pass


def dropped_of(doc_name: str) -> list:
    """Names of ``doc_name``'s lights the budget left out at the last sync (``light_display`` shows the rest)."""
    return list(_DROPPED.get(doc_name, ()))


def scene_bounds(doc, parts=None):
    """The model box the effects are fitted to: the one cached scene box (``scene_box``, measured off the GUI
    thread; None, and asked for, while it is not known). A document whose visible model has no shape (only meshes
    or points) is measured on the Coin scene instead, on the GUI thread, as before."""
    if not scene_box.measured(doc):
        scene_box.ensure(doc)
        return None
    box = scene_box.box(doc)
    if box is None and parts is not None:
        return nodes.scene_bound_box(parts, doc)
    return box


def settings_of(doc) -> fx.Settings:
    scene = fx.scene_object(doc)
    preview = PREVIEW.get(getattr(doc, "Name", None))  # PLAN-028 PB (PN08)
    return fx.read_settings(_Preview(scene, preview) if preview else scene)


# PLAN-028 PB (PN08) ------------------------------------------------------------- Scene Settings live preview
#: document name -> {scene property: value} that the open Scene Settings panel shows before Done
PREVIEW: dict = {}


class _Preview:
    """The scene object with the panel's values on top (the document is not touched)."""

    def __init__(self, scene, values):
        self._scene, self._values = scene, values

    def __getattr__(self, name):
        if name in self._values:
            return self._values[name]
        if self._scene is None:
            raise AttributeError(name)
        return getattr(self._scene, name)


def lights_of(doc) -> list:
    return [fx.read_light(obj) for obj in fx.light_objects(doc)]


# ------------------------------------------------------------------ mirrors
class _Mirrors:
    def __init__(self):
        c = nodes.coin()
        self.casters = c.SoGroup()
        self.casters.ref()
        self.caster_scene = shadows.caster_scene(self.casters)
        self.caster_scene.ref()
        self.ao = c.SoGroup()
        self.ao.ref()
        # BUG-4710: the section's caps as the AO depth pass draws them: a step into the kept side, then the caps
        self.cut = c.SoSeparator()
        self.cut.ref()
        self.cut_step = c.SoTranslation()
        self.caps = c.SoGroup()
        self.cut.addChild(self.cut_step)
        self.cut.addChild(self.caps)
        self.step = (0.0, 0.0, 0.0)
        self.sectioned = False  # the view had a section at its last sync
        # BUG-4468: the addresses each private group holds, as set here
        self.held = {"casters": [], "ao": [], "caps": []}

    def release(self):
        for group in (self.casters, self.ao, self.caps):
            group.removeAllChildren()
        self.caster_scene.removeAllChildren()
        self.held = {"casters": [], "ao": [], "caps": []}
        for node in (self.caster_scene, self.casters, self.ao, self.cut):  # BUG-4455: the refs taken in __init__
            node.unref()


#: BUG-4710: how far inside the kept side the AO depth pass draws a section's caps, as a part of the scene diagonal.
#: A cap lies in its clip plane, and the pass is drawn with that plane in force: at no distance the plane cuts the
#: cap away, or not, by rounding. Far below the smallest occlusion radius (6 % of the diagonal by default).
CAP_STEP = 1e-3


def mirrors_of(view, parts, doc, section=None, box=None) -> _Mirrors:
    """``section``: the view's ``nodes.section_nodes(parts)``; ``box``: the scene box, when it is known."""
    mirrors = _MIRRORS.get(id(view))
    if mirrors is None:
        mirrors = _MIRRORS[id(view)] = _Mirrors()
    roots = nodes.object_roots(parts)   # BUG-4468: one pivy read per child serves both passes
    clips, caps = section if section is not None else ((), ())
    cut = []
    if caps or mirrors.held.get("caps"):
        nodes.set_children(mirrors.caps, caps, current=mirrors.held.get("caps"))
        mirrors.held["caps"] = [nodes.node_address(node) for node in caps]
    if caps:
        step = nodes.into_kept_side(clips, CAP_STEP * fx.diagonal(box) if box else 0.0)
        if step != mirrors.step:  # not at every poll: a field set again redraws the view
            mirrors.step = step
            mirrors.cut_step.translation.setValue(*step)
        cut = [mirrors.cut]
    for key, group, wanted in (
            ("casters", mirrors.casters, nodes.geometry_nodes(parts, doc, roots=roots)),
            ("ao", mirrors.ao, cut + nodes.geometry_nodes(parts, doc, skip_transparent=True, keep_grid=True,
                                                          roots=roots))):
        nodes.set_children(group, wanted, current=mirrors.held[key])
        mirrors.held[key] = [nodes.node_address(node) for node in wanted]
    return mirrors


# ------------------------------------------------------------------ lights
def view_light_count(view) -> int:
    """Lights the view itself has switched on (headlight, fill, back light), our own left out."""
    c = nodes.coin()
    try:
        root = view.getViewer().getSoRenderManager().getSceneGraph()
    except Exception:  # noqa: BLE001
        return 1
    search = c.SoSearchAction()
    search.setType(c.SoLight.getClassTypeId())
    search.setInterest(c.SoSearchAction.ALL)
    search.apply(root)
    ours = (LIGHTS_NAME, shadows.LIGHTS_NAME)
    count = 0
    for path in search.getPaths():
        light = path.getTail()
        if not c.cast(light.getField("on"), "SoSFBool").getValue():
            continue
        if any(nodes.name_of(path.getNode(i)) in ours for i in range(path.getLength())):
            continue
        count += 1
    return max(count, 1)


def _place_plain_lights(parts, plain) -> None:
    """Lights without shadows go just before the model slot (a light lights what follows it)."""
    group = nodes.find_child(parts.root, LIGHTS_NAME)
    if group is None:
        if not plain:
            return
        group = nodes.coin().SoGroup()
        group.setName(LIGHTS_NAME)
        parts.root.insertChild(group, max(parts.slot_index(), 0))
    elif not plain:
        parts.root.removeChild(group)
        return
    nodes.set_children(group, plain)


# ------------------------------------------------------------------ shadows
def release_document(doc) -> None:
    """BUG-4506: free the shadow groups of every view of ``doc`` before its views close (Gui document observer)."""
    for view in nodes.views_of(doc):
        try:
            navigation.forget(view)  # its watcher holds a reference on the group
            _unwrap(nodes.SceneParts(view, shadows.GROUP_NAME), view)
        except Exception as exc:  # noqa: BLE001 - never break closing a document
            _console("Warning", "scene effects: releasing shadows failed: %s" % exc)


def _unwrap(parts, view=None) -> None:
    """Put the model slot back in the root in place of our shadow group; with ``view`` free the group's shadow
    maps in that view's GL context (BUG-4506, see shadows.release)."""
    wrapper = parts.wrapper
    if wrapper is None:
        return
    wrapper.ref()  # kept until its light caches are freed
    inner = wrapper.getChild(wrapper.getNumChildren() - 1)
    inner.ref()
    index = parts.root.findChild(wrapper)
    wrapper.removeChild(inner)
    parts.root.replaceChild(index, inner)
    inner.unref()
    parts.wrapper, parts.slot = None, inner
    if view is not None:
        try:
            shadows.release(wrapper, view)
        except Exception as exc:  # noqa: BLE001 - a display helper never breaks the application
            _console("Warning", "scene effects: freeing shadow maps failed: %s" % exc)
    wrapper.unref()


def _sync_shadows(parts, settings, casting, mirrors, box, view) -> None:
    if not (settings.shadows and casting and not navigation.is_editing()):
        _unwrap(parts, view)
        return
    if parts.wrapper is None:
        wrapper, light_group = shadows.make_group()
        if wrapper is None:
            return
        slot = parts.slot
        slot.ref()
        index = parts.slot_index()
        parts.root.replaceChild(index, wrapper)
        wrapper.addChild(slot)
        slot.unref()
        parts.wrapper, parts.slot = wrapper, wrapper
    else:
        light_group = nodes.find_child(parts.wrapper, shadows.LIGHTS_NAME)
    shadows.apply_settings(parts.wrapper, settings, view)
    for node in casting:
        shadows.set_map_scene(node, mirrors.caster_scene)
        shadows.fit_to(node, box)
    if light_group is not None:
        nodes.set_children(light_group, casting)


def _after_slot(parts, node) -> None:
    """Put ``node`` right after the model slot (before the overlays added later), or leave it if it is there."""
    index = parts.root.findChild(node)
    wanted = parts.slot_index() + 1
    if index == wanted:
        return
    if index >= 0:
        parts.root.removeChild(index)
        wanted = parts.slot_index() + 1
    parts.root.insertChild(node, wanted)


# ------------------------------------------------------------------ catcher
def _sync_catcher(parts, settings, mirrors, box, light_list) -> None:
    existing = nodes.find_child(parts.root, shadow_catcher.ROOT_NAME)
    if not settings.catcher or box is None or not ambient_occlusion.available():
        if existing is not None:
            parts.root.removeChild(existing)
        return
    resolution = fx.CATCHER_RESOLUTION.get(settings.shadow_quality, 1024)
    wanted = shadow_catcher.signature(resolution, mirrors.caster_scene)
    if existing is not None and shadow_catcher.current_signature(existing) != wanted:
        parts.root.removeChild(existing)
        existing = None
    if existing is None:
        existing = shadow_catcher.build(mirrors.caster_scene, settings.shadow_quality)
    _after_slot(parts, existing)
    shadow_catcher.update(existing, box, fx.catcher_direction(light_list),
                          settings.shadow_darkness, settings.shadow_softness)


# ------------------------------------------------------------------ ambient occlusion
def _sync_ao(parts, settings, mirrors, box, view) -> None:
    existing = nodes.find_child(parts.root, ambient_occlusion.ROOT_NAME)
    radius = fx.ao_radius(settings.ao_radius, box) if settings.ao else 0.0
    camera = view.getCameraNode() if settings.ao else None
    if not (settings.ao and ambient_occlusion.available() and radius > 0 and camera is not None
            and settings.ao_intensity > 0 and not navigation.is_editing()):
        if existing is not None:
            parts.root.removeChild(existing)
        return
    width, height = nodes.viewport_size(view)
    if width < 8 or height < 8:
        return
    (w, h), _ao = fx.ao_texture_sizes(width, height, settings.ao_quality, ambient_occlusion.MAX_TEXTURE)
    wanted = ambient_occlusion.signature(w, h, camera, mirrors.ao, radius, settings.ao_intensity,
                                         settings.ao_quality)
    if existing is not None and ambient_occlusion.current_signature(existing) != wanted:
        parts.root.removeChild(existing)
        existing = None
    if existing is None:
        existing = ambient_occlusion.build(width, height, camera, mirrors.ao, radius, settings.ao_intensity,
                                           settings.ao_quality)
    # after the catcher, if any: the catcher's stain is part of the picture AO darkens
    catcher = nodes.find_child(parts.root, shadow_catcher.ROOT_NAME)
    index = parts.root.findChild(existing)
    wanted_index = (parts.root.findChild(catcher) if catcher is not None else parts.slot_index()) + 1
    if index != wanted_index:
        if index >= 0:
            parts.root.removeChild(index)
            wanted_index = (parts.root.findChild(catcher) if catcher is not None else parts.slot_index()) + 1
        parts.root.insertChild(existing, wanted_index)


# ------------------------------------------------------------------ sync
def sync_view(view, doc, settings=None, light_list=None) -> dict:
    """Bring one view in line; returns what it holds now (for checks and the MCP state)."""
    settings = settings if settings is not None else settings_of(doc)
    light_list = light_list if light_list is not None else lights_of(doc)
    parts = nodes.SceneParts(view, shadows.GROUP_NAME)
    if not parts.valid():
        return {"valid": False}
    reason = shadows.availability(view) if settings.shadows else ""
    section = nodes.section_nodes(parts)
    use_shadows = settings.shadows and not reason and not section[0]
    if reason:
        warn_once("shadows:" + reason, reason)
    elif settings.shadows and section[0]:
        _user_warning_once("section-shadows", "Real-time shadows are off while the section view is on (they "
                                              "cannot follow the cut); they return when the section is cleared", message=True)
    elif not section[0]:
        _WARNED.discard("section-shadows")  # said again at the next section
    kept, dropped = fx.light_budget(light_list, view_light_count(view))
    if dropped:
        _user_warning_once("budget:" + ",".join(light.name for light in dropped),
                           "OpenGL draws %d lights and this view uses %d of them; not shown: %s"
                           % (fx.MAX_GL_LIGHTS, fx.MAX_GL_LIGHTS - (len(kept) - len([k for k in kept if not k.on])),
                              ", ".join(light.label for light in dropped)))
    plain, casting = lights.build(view, kept, use_shadows)
    if use_shadows and not casting:
        _status_note_once("nocaster", "Shadows are on but no sun or spot light casts shadows; add one, or switch "
                              "Cast Shadows on for a light")
    box = scene_bounds(doc, parts) if settings.any else None  # measured off the GUI thread
    mirrors = mirrors_of(view, parts, doc, section, box)
    mirrors.sectioned = bool(section[0])
    _sync_shadows(parts, fx.Settings(**{**settings.__dict__, "shadows": use_shadows}), casting, mirrors, box, view)
    _place_plain_lights(parts, plain)
    _sync_catcher(parts, settings, mirrors, box, kept)
    _sync_ao(parts, settings, mirrors, box, view)
    ao_root = nodes.find_child(parts.root, ambient_occlusion.ROOT_NAME)
    navigation.update(view, settings.navigation_mode, settings.resume_delay_ms, ao_root, parts.wrapper)
    return {"valid": True, "shadows": parts.wrapper is not None, "casting": len(casting), "plain": len(plain),
            "catcher": nodes.find_child(parts.root, shadow_catcher.ROOT_NAME) is not None,
            "ao": ao_root is not None, "unavailable": reason, "dropped": [light.name for light in dropped],
            "box": box, "section": mirrors.sectioned}


def sync_document(doc) -> list:
    """Bring every 3D view of ``doc`` in line with it; never raises into the caller."""
    if doc is None:
        return []
    try:
        settings, light_list, views = settings_of(doc), lights_of(doc), nodes.views_of(doc)
    except ReferenceError:
        return []
    results = []
    for view in views:
        try:
            results.append(sync_view(view, doc, settings, light_list))
        except Exception as exc:  # noqa: BLE001 - a display helper never breaks the application
            _console("Error", "scene effects: view update failed: %s" % exc)
    dropped = {name for result in results for name in result.get("dropped", ())}
    _DROPPED[doc.Name] = [light.name for light in light_list if light.name in dropped]
    if not _BATCH[0]:  # D-B079-8: a batch does these once at its end, not once per document (N x N reads)
        _forget_closed_views()
        _update_watch()
    return results


#: D-B079-8: [True while `_run_pending` / `resync_all` sync many documents in one turn]
_BATCH = [False]


def _batch(docs, sync) -> None:
    """Sync each of `docs`, then forget closed views and update the watch once: per document they read every open
    document, so a sync of all 76 open documents (each new window) read the scene settings 76 x 76 times and held the
    GUI thread for seconds."""
    _BATCH[0] = True
    try:
        for doc in docs:
            sync(doc)
    finally:
        _BATCH[0] = False
    _forget_closed_views()
    _update_watch()


def _forget_closed_views() -> None:
    try:
        import FoamApp  # noqa: PLC0415

        alive = {id(view) for doc in FoamApp.listDocuments().values() for view in nodes.views_of(doc)}
    except Exception:  # noqa: BLE001
        return
    navigation.forget_except(alive)
    open_names = set(FoamApp.listDocuments())
    for name in [n for n in _DROPPED if n not in open_names]:
        _DROPPED.pop(name, None)
    lights.forget(alive)
    for key in [k for k in _MIRRORS if k not in alive]:
        _MIRRORS.pop(key).release()


def schedule_sync(doc=None, every=True) -> None:
    """Sync ``doc`` (default every open document; none with ``every=False``) shortly, once, on the GUI thread;
    safe from anywhere."""
    install()
    if doc is None and not every:
        return
    try:
        import FoamApp  # noqa: PLC0415

        names = [doc.Name] if doc is not None else list(FoamApp.listDocuments())
    except (ReferenceError, Exception):  # noqa: BLE001
        return
    _PENDING.update(names)
    bridge = _HOOKS.get("bridge")
    if bridge is not None:
        bridge.wake.emit()


def _run_pending() -> None:
    import FoamApp  # noqa: PLC0415

    from . import sync_now  # noqa: PLC0415 - the package syncs the views (here), then the gizmos and the card

    names = list(_PENDING)
    _PENDING.clear()
    documents = FoamApp.listDocuments()
    _batch([documents[name] for name in names if name in documents], sync_now)


def resync_all() -> None:
    import FoamApp  # noqa: PLC0415

    _batch(list(FoamApp.listDocuments().values()), sync_document)


# ------------------------------------------------------------------ hooks
#: PLAN-028 PA (NV06) / PC (SH09): the pick panels and the sketch pause live in ``pauses``; the panel
#: names stay here for the rig's callers.
from . import pauses  # noqa: E402 - imports navigation only

PICK_PANELS = pauses.PICK_PANELS


def is_pick_panel(class_names) -> bool:
    """Whether any of the widget class names (``Gui::TaskView::TaskFeaturePick`` ...) is a pick panel."""
    return any(str(name).split("::")[-1] in PICK_PANELS for name in class_names)


def install() -> None:
    """Install the sync timer, the effect watch and the sketch pause (``pauses``) once (``Gui.scene_fx.install``;
    also on first use). The document observer is the package's: one for the lights, the gizmos and the effects."""
    if _HOOKS:
        return
    import FoamGui  # noqa: PLC0415
    from PySide import QtCore, QtWidgets  # noqa: PLC0415

    class Bridge(QtCore.QObject):
        wake = QtCore.Signal()

    window = FoamGui.getMainWindow()
    bridge = Bridge(window)
    timer = QtCore.QTimer(bridge)
    timer.setSingleShot(True)
    timer.setInterval(SYNC_DELAY_MS)
    timer.timeout.connect(_run_pending)
    bridge.wake.connect(timer.start)  # queued from another thread: started on the GUI thread
    watch = QtCore.QTimer(bridge)
    watch.setInterval(WATCH_INTERVAL_MS)
    watch.timeout.connect(_watch)
    from ..idle_gate import manage  # noqa: PLC0415 - BUG-2525: asleep while idle once every scene box is known

    manage(watch, quiet=_watch_quiet)
    from . import pauses  # noqa: PLC0415 - PLAN-028 PC (SH09): the sketch pause (edit, selection, creation, pick panels)

    pauses.install(resync_all)
    edits = pauses
    _HOOKS.update(bridge=bridge, timer=timer, watch=watch, edits=edits)
    mdi = window.findChild(QtWidgets.QMdiArea) if window is not None else None
    if mdi is not None:  # a view opened later (New View, split) gets the effects too
        # OD-6 (D-B079-8/9): only the document whose view came to the front; every document per activation made
        # opening the Nth model sync N documents
        mdi.subWindowActivated.connect(lambda *_args: schedule_sync(_front_document(), every=False))


def activated_documents(front, open_names) -> list:
    """OD-6: the names a view activation syncs: the document in front, when it is open; none otherwise (a window
    with no document, such as a dependency graph). Pure."""
    return [front] if front and front in open_names else []


def _front_document():  # pragma: no cover - GUI
    """The App document of the view in front, or None (nothing is synced then)."""
    try:
        import FoamApp  # noqa: PLC0415
        import FoamGui  # noqa: PLC0415

        front = FoamGui.activeDocument()
        names = activated_documents(front.Document.Name if front is not None else "", FoamApp.listDocuments())
        return FoamApp.getDocument(names[0]) if names else None
    except Exception:  # noqa: BLE001 - a document closing while its view goes
        return None


def _effect_documents() -> list:
    import FoamApp  # noqa: PLC0415

    return [doc for doc in FoamApp.listDocuments().values() if settings_of(doc).any]


def _watch_quiet() -> bool:
    """BUG-2525: what the watch polls (view size, camera node, scene size) changes only with activity (a resize, a
    projection switch, a document change), so it may sleep once the scene box of every document with AO is known."""
    return not scene_box.busy() and all(scene_box.measured(doc) for doc in _effect_documents() if settings_of(doc).ao)


def _update_watch() -> None:
    watch = _HOOKS.get("watch")
    if watch is None:
        return
    if _effect_documents():
        if not watch.isActive():
            watch.start()
    elif watch.isActive():
        watch.stop()


def _watch() -> None:
    """AO depends on the view size, its camera node (replaced when switching projection) and, with the automatic
    radius, the scene size; none of these can be observed from Python, so they are polled (nothing is touched
    unless something changed). The navigation watcher needs the current camera node too."""
    try:
        docs = _effect_documents()
        if not docs:
            _HOOKS["watch"].stop()
            return
        from . import pauses  # noqa: PLC0415 - PLAN-028 PC (SH09): a plane-pick / attachment panel opened

        pauses.poll()
        for doc in docs:
            settings = settings_of(doc)
            for view in nodes.views_of(doc):
                parts = nodes.SceneParts(view, shadows.GROUP_NAME)
                if not parts.valid():
                    continue
                section = nodes.section_nodes(parts)
                known = _MIRRORS.get(id(view))
                if known is not None and known.sectioned != bool(section[0]):
                    schedule_sync(doc)  # BUG-4710: a section made or cleared outside the Section View panel
                if settings.ao:
                    box = scene_bounds(doc, parts)
                    _sync_ao(parts, settings, mirrors_of(view, parts, doc, section, box), box, view)
                ao_root = nodes.find_child(parts.root, ambient_occlusion.ROOT_NAME)
                navigation.update(view, settings.navigation_mode, settings.resume_delay_ms, ao_root, parts.wrapper)
    except Exception:  # noqa: BLE001 - a periodic helper never raises into Qt
        pass


def effects_in(view) -> list:
    """The effects drawn in ``view`` now: a subset of ("shadows", "shadow_catcher", "ambient_occlusion")."""
    parts = nodes.SceneParts(view, shadows.GROUP_NAME)
    if not parts.valid():
        return []
    out = []
    if parts.wrapper is not None:
        out.append("shadows")
    if nodes.find_child(parts.root, shadow_catcher.ROOT_NAME) is not None:
        out.append("shadow_catcher")
    if nodes.find_child(parts.root, ambient_occlusion.ROOT_NAME) is not None:
        out.append("ambient_occlusion")
    return out
