# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica (real-time shadows with SoShadowGroup, modified for FoamCAD)
"""Real-time shadows with Coin's own ``SoShadowGroup``.

pivy has no Python classes for the shadow nodes, so they are created from their type names and set
through the generic field interface. The shadow group replaces the fixed-function lighting of what is
inside it with a per-pixel lighting shader; lights inside it cast shadows (Coin casts from
``SoShadowDirectionalLight`` and ``SoShadowSpotLight`` only: a point light cannot cast), lights outside
still light the scene but cast none.

FoamCAD puts the group around the model slot only (see ``nodes``): overlays, handles and the
selection drawn on top stay outside it, unshadowed.
"""

from __future__ import annotations

from foamcad.scene import fx

from . import nodes

GROUP_NAME = "FoamCADShadows"
LIGHTS_NAME = "FoamCADShadowLights"
GL_MAX_TEXTURE_SIZE = 0x0D33

_max_texture = [0]
_reason = [None]  # why shadows are unavailable, once known ("" = available)


def load_gl_widget_type() -> None:
    """BUG-4534: a view's viewport reaches Python typed by the PySide modules loaded when its wrapper is made. Until
    QtOpenGLWidgets is imported, a QOpenGLWidget comes back as a plain QWidget (no isValid, makeCurrent,
    context), so ``release`` failed on every closed view and no shadow map was ever freed (4-5.6 MiB each)."""
    try:
        from PySide6 import QtOpenGLWidgets  # noqa: F401, PLC0415
    except ImportError:  # plain CPython without Qt: nothing to type
        pass


def _gl_context(view):
    """The view's GL context, made current (Coin's view leaves it current, but not always)."""
    try:
        widget = view.graphicsView().viewport()
        widget.makeCurrent()
        return widget.context()
    except Exception:  # noqa: BLE001
        try:
            from PySide import QtGui  # noqa: PLC0415

            return QtGui.QOpenGLContext.currentContext()
        except Exception:  # noqa: BLE001
            return None


def max_texture_size(view=None) -> int:
    """GL_MAX_TEXTURE_SIZE of the view's GPU, 0 when it cannot be read (not cached then)."""
    if _max_texture[0]:
        return _max_texture[0]
    size = 0
    context = _gl_context(view) if view is not None else None
    if context is not None:
        try:
            value = context.functions().glGetIntegerv(GL_MAX_TEXTURE_SIZE)
            size = int(value[0] if isinstance(value, (list, tuple)) else value)
        except Exception:  # noqa: BLE001 - binding without glGetIntegerv
            size = 0
    if size >= 1024:
        _max_texture[0] = size
    return size


def availability(view=None) -> str:
    """"" when real-time shadows can run, else why not, in words for the user."""
    if _reason[0] is not None and (_reason[0] or view is None):
        return _reason[0]
    for name in ("SoShadowGroup", "SoShadowDirectionalLight", "SoShadowSpotLight"):
        if not nodes.type_known(name):
            _reason[0] = ("Real-time shadows need Coin's %s, which this FoamCAD's Coin does not have; "
                          "the shadow catcher still works" % name)
            return _reason[0]
    context = _gl_context(view) if view is not None else None
    if context is not None:
        try:
            fmt = context.format()
            modern = (fmt.majorVersion(), fmt.minorVersion()) >= (3, 0)
            if not modern and not context.hasExtension(b"GL_ARB_texture_float"):
                _reason[0] = ("Real-time shadows need floating-point textures (OpenGL 3.0 or "
                              "GL_ARB_texture_float), which this graphics driver does not offer")
                return _reason[0]
        except Exception:  # noqa: BLE001 - cannot tell: let Coin try
            pass
        _reason[0] = ""
    return ""


def caster_scene(model):
    """The scene the shadow maps are drawn from: the model only, transparency off.

    Left alone Coin draws the maps from the whole shadow group with the view's own render action; a
    transparent object then queues a delayed path from inside the map pass, which Coin later replays from
    the wrong root (a crash). The maps draw the view provider roots (``model``) opaque instead."""
    c = nodes.coin()
    scene = c.SoSeparator()
    transparency = c.SoTransparencyType()
    transparency.value = c.SoTransparencyType.NONE
    transparency.setOverride(True)
    scene.addChild(transparency)
    scene.addChild(model)
    return scene


def set_map_scene(light, scene) -> None:
    found = light.getField("shadowMapScene")
    if found is None:
        return
    found = nodes.coin().cast(found, "SoSFNode")
    if not nodes.same_node(found.getValue(), scene):
        found.setValue(scene)


def fit_to(light, box) -> None:
    """Aim a directional light's shadow map at the model box (left alone Coin sizes it on everything in the
    group and the shadows lose most of their resolution). Spot lights size it from their cone."""
    if light.getField("bboxSize") is None:
        return
    center, size = fx.fit_box(box)
    nodes.set_vec3(light, "bboxCenter", center)
    nodes.set_vec3(light, "bboxSize", size)


def make_group():
    """(ShadowGroup [ Group(casting lights) ], the lights group); the model slot is added by the caller."""
    group = nodes.new_node("SoShadowGroup")
    if group is None:
        return None, None
    group.setName(GROUP_NAME)
    nodes.set_field(group, "quality", 1.0)      # per-pixel lighting
    nodes.set_field(group, "threshold", 0.1)
    # Coin's default epsilon (0.00001) leaves dark smudges on lit faces next to their own edges ("acne")
    nodes.set_field(group, "epsilon", 0.0003)
    lights = nodes.coin().SoGroup()
    lights.setName(LIGHTS_NAME)
    group.addChild(lights)
    drawer = nodes.new_node("SoSeeThroughInGroup")
    if drawer is not None:  # BUG-5043: see-through shapes are drawn from here, not each with new shadow maps
        group.addChild(drawer)
    return group, lights


def apply_settings(group, settings: fx.Settings, view=None) -> None:
    """Push darkness, softness and quality to a shadow group."""
    nodes.set_float(group, "intensity", settings.shadow_darkness)
    nodes.set_float(group, "smoothBorder", settings.shadow_softness)
    nodes.set_float(group, "precision", fx.shadow_precision(settings.shadow_quality, max_texture_size(view)))


def set_active(group, on: bool) -> None:
    """Switch the shadow pass on or off without rebuilding anything (navigation pause)."""
    found = group.getField("isActive") if group is not None else None
    if found is None:
        return
    found = nodes.coin().cast(found, "SoSFBool")
    if bool(found.getValue()) != bool(on):
        found.setValue(bool(on))


def release(group, view) -> None:
    """BUG-4506: free a shadow group's light caches (its shadow maps) in ``view``'s GL context before it goes.

    Coin's SoShadowLightCache keeps a copy of the path to its light, and that path starts at the SoShadowGroup: with
    a casting light in it the group refs itself and was never deleted, so its shadow maps (4-5.6 MiB of the driver's
    write-combined memory each) stayed for the life of the process, once per closed view or shadows-off. Coin
    deletes the caches only while rendering the group with fewer lights than it has caches, so the lights go and
    the view's own render action traverses the group once with its context current. The caller has taken the
    model out of the group first, so nothing is drawn; the GL objects go on the context's next use or close."""
    lights = nodes.find_child(group, LIGHTS_NAME)
    if lights is not None:
        lights.removeAllChildren()
    set_active(group, True)  # Coin updates its light caches only in an active shadow pass
    load_gl_widget_type()
    viewport = view.graphicsView().viewport()
    if not viewport.isValid():  # never drawn: no context, no caches
        return
    viewport.makeCurrent()
    try:
        view.getViewer().getSoRenderManager().getGLRenderAction().apply(group)
    finally:
        viewport.doneCurrent()
