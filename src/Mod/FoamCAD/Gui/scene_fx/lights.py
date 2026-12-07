# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
"""Coin light nodes for a document's ``FoamCADLight`` objects, one set per 3D view.

The document holds the lights (PLAN-028 A2, ``CAD.SCENE.LIGHT.*``); the view only mirrors them. A
light that casts shadows while shadows are on is a ``SoShadowDirectionalLight`` / ``SoShadowSpotLight``
and goes inside the shadow group; every other light is a plain Coin light placed just before the
model slot. A node is reused while its kind and class stay the same, so moving a light (a gizmo drag)
only rewrites its fields.

These are the only Coin nodes of the scene lights (PLAN-028 integration): ``rig`` builds them, and a gizmo drag
or the light card writes them through ``write_live`` (Coin only; the document changes on release).
"""

from __future__ import annotations

import math

from foamcad.scene import fx

from . import nodes

#: id(view) -> {(light name, node type): node}
_NODES: dict = {}

_PLAIN = {fx.POINT: "SoPointLight", fx.DIRECTIONAL: "SoDirectionalLight", fx.SPOT: "SoSpotLight"}
_CASTING = {fx.DIRECTIONAL: "SoShadowDirectionalLight", fx.SPOT: "SoShadowSpotLight"}


def node_type(light: fx.Light, casting: bool) -> str:
    """The Coin class name for ``light`` (pure)."""
    if casting and light.kind in _CASTING:
        return _CASTING[light.kind]
    return _PLAIN.get(light.kind, "SoDirectionalLight")


def _node(view, light: fx.Light, casting: bool):
    store = _NODES.setdefault(id(view), {})
    kind = node_type(light, casting)
    key = (light.name, kind)
    node = store.get(key)
    if node is None:
        node = nodes.new_node(kind, keep=True)  # kept: it leaves and re-enters the graph as shadows toggle
        if node is None:
            return None
        node.setName("FoamCADLightNode_" + "".join(ch if ch.isalnum() else "_" for ch in light.name))
        store[key] = node
    _write(node, light)
    return node


def _write(node, light: fx.Light) -> None:
    nodes.set_bool(node, "on", light.on)
    nodes.set_vec3(node, "color", light.color)
    nodes.set_float(node, "intensity", light.intensity)
    if light.kind != fx.POINT:
        nodes.set_vec3(node, "direction", light.direction)
    if light.kind != fx.DIRECTIONAL:
        nodes.set_vec3(node, "location", light.location)
    if light.kind == fx.SPOT:
        nodes.set_float(node, "cutOffAngle", math.radians(light.cutoff_deg))
        nodes.set_float(node, "dropOffRate", light.drop_off)


def build(view, lights, shadows_on: bool):
    """(plain nodes, casting nodes) for ``lights`` (``fx.Light``) in ``view``."""
    plain, casting = [], []
    wanted = set()
    for light in lights:
        cast = shadows_on and light.casting
        node = _node(view, light, cast)
        if node is None:
            continue
        wanted.add((light.name, node_type(light, cast)))
        (casting if cast else plain).append(node)
    store = _NODES.get(id(view), {})
    for key in [k for k in store if k not in wanted]:
        store.pop(key).unref()
    return plain, casting


def nodes_named(light_name: str) -> list:
    """The Coin nodes of the light ``light_name`` in every view (one per view)."""
    return [node for store in _NODES.values() for (name, _kind), node in store.items() if name == light_name]


def write_live(light: fx.Light) -> None:
    """Show ``light`` (shown values, not stored ones) on its nodes in every view; nothing else changes."""
    for node in nodes_named(light.name):
        _write(node, light)


def forget(view_ids) -> None:
    """Free the nodes of views that are gone (``view_ids``: the ids still alive)."""
    for key in [k for k in _NODES if k not in view_ids]:
        for node in _NODES.pop(key).values():
            node.unref()
