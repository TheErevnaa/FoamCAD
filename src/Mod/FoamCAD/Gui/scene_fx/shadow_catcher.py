# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica (shadow catcher, modified for FoamCAD)
"""Shadow catcher: the soft shadow of the model on an invisible ground at its lowest point.

The model is drawn from above into a texture, sheared along the light so that every point lands where
its shadow falls on the ground (``fx.catcher_matrix``). A quad on the ground then shows the blurred
silhouette as a transparent dark stain. No floor object is needed.

The texture depends on the model and the light only, never on the camera: Coin redraws a scene
texture only when something in its scene changes, so the catcher costs nothing while navigating.
A light grazing the ground is held at the upstream slope (unit z at most -0.25, ``fx.clamp_elevation``).
It works with or without the real-time shadows.
"""

from __future__ import annotations

from foamcad.scene import fx

from . import ambient_occlusion as ao
from . import nodes

ROOT_NAME = "FoamCADCatcher"

VERTEX = """#version 120
varying vec2 fx_uv;
void main() {
    fx_uv = gl_MultiTexCoord0.xy;
    gl_Position = ftransform();
}
"""

FRAGMENT = """#version 120
uniform sampler2D fx_tex;
uniform float fx_blur;
uniform float fx_dark;
varying vec2 fx_uv;
void main() {
    float cover = 0.0;
    for (int x = -3; x <= 3; x++) {
        for (int y = -3; y <= 3; y++) {
            cover += texture2D(fx_tex, fx_uv + vec2(float(x), float(y)) * fx_blur / 3.0).a;
        }
    }
    cover /= 49.0;
    if (cover < 0.004) discard;
    gl_FragColor = vec4(0.0, 0.0, 0.0, fx_dark * cover);
}
"""


def signature(resolution, caster_scene) -> str:
    return "%d|%x" % (resolution, nodes.node_address(caster_scene))


def current_signature(root):
    info = nodes.find_child(root, ROOT_NAME + "Info")
    return info.string.getValue().getString() if info is not None else None


def _named(node, suffix):
    node.setName(ROOT_NAME + suffix)
    return node


def build(caster_scene, quality):
    c = nodes.coin()
    resolution = fx.CATCHER_RESOLUTION.get(quality, fx.CATCHER_RESOLUTION["Medium"])

    scene = c.SoSeparator()
    scene.addChild(ao.depth(False))
    scene.addChild(ao.depth(True))
    scene.addChild(_named(c.SoOrthographicCamera(), "Camera"))
    flat = c.SoLightModel()
    flat.model = c.SoLightModel.BASE_COLOR
    flat.setOverride(True)
    scene.addChild(flat)
    scene.addChild(ao.hide_lines())
    scene.addChild(_named(c.SoMatrixTransform(), "Matrix"))
    scene.addChild(caster_scene)
    tex = ao.texture(resolution, resolution, c.SoSceneTexture2.RGBA8, scene)
    tex.setName(ROOT_NAME + "Texture")

    root = c.SoSeparator()
    root.setName(ROOT_NAME)
    info = c.SoInfo()
    info.setName(ROOT_NAME + "Info")
    info.string = signature(resolution, caster_scene)
    root.addChild(info)
    root.addChild(_named(c.SoInfo(), "State"))
    body = _named(nodes.skip_bounding_group(), "Body")  # the ground quad never widens "fit all"
    root.addChild(body)
    ao.overlay_body(body)
    body.addChild(ao.unit(0))
    body.addChild(tex)
    # after the texture (see ao.depth): hidden by the model in front of it, hiding nothing itself
    depth = c.SoDepthBuffer()
    depth.test = True
    depth.write = False
    body.addChild(depth)
    blur = _named(ao.float_parameter("fx_blur", 0.0), "Blur")
    dark = _named(ao.float_parameter("fx_dark", 0.0), "Dark")
    body.addChild(ao.program(VERTEX, FRAGMENT, [ao.sampler("fx_tex", 0), blur, dark]))
    uv = c.SoTextureCoordinate2()
    uv.point.setValues(0, 4, [(0, 0), (1, 0), (1, 1), (0, 1)])
    body.addChild(uv)
    body.addChild(_named(c.SoCoordinate3(), "Quad"))
    face = c.SoFaceSet()
    face.numVertices.setValue(4)
    body.addChild(face)
    # the parameters also as children of the root, so that they are found again by name
    params = _named(c.SoGroup(), "Params")
    root.addChild(params)
    params.addChild(blur)
    params.addChild(dark)
    return root


def _find(root, suffix):
    """A named node of the catcher: in its root, body, parameters or the texture's scene (a search action does
    not look inside a scene texture)."""
    holders = [root] + [nodes.find_child(root, ROOT_NAME + name) for name in ("Body", "Params")]
    holders = [group for group in holders if group is not None]
    tex = nodes.find_child(holders[1], ROOT_NAME + "Texture") if len(holders) > 1 else None
    if tex is not None:
        holders.append(tex.scene.getValue())
    for group in holders:
        node = nodes.find_child(group, ROOT_NAME + suffix)
        if node is not None:
            return node
    return None


def state_text(box, direction, darkness, softness) -> str:
    return "%s|%s|%.4g|%.4g" % (",".join("%.6g" % v for v in box),
                                ",".join("%.5g" % v for v in (direction or fx.DEFAULT_CATCHER_DIRECTION)),
                                darkness, softness)


def update(root, box, direction, darkness, softness) -> bool:
    """Fit the catcher to the model ``box`` and the light; nothing is touched (no redraw) if neither changed."""
    c = nodes.coin()
    state = state_text(box, direction, darkness, softness)
    info = _find(root, "State")
    if info is None or info.string.getValue().getString() == state:
        return False
    info.string = state
    cx, cy, side, z0 = fx.catcher_footprint(box, direction)
    height = max(box[5] - box[2], 0.0)
    half = side / 2.0
    _find(root, "Matrix").matrix.setValue(c.SbMatrix(*fx.catcher_matrix(direction, z0)))
    camera = _find(root, "Camera")
    distance = side + height
    camera.position.setValue(cx, cy, z0 + distance)
    camera.orientation.setValue(c.SbRotation())          # looking down, +Y up
    camera.aspectRatio = 1.0
    camera.height = side
    camera.nearDistance = distance * 0.5
    camera.farDistance = distance * 1.5
    camera.focalDistance = distance
    _find(root, "Quad").point.setValues(0, 4, [(cx - half, cy - half, z0), (cx + half, cy - half, z0),
                                               (cx + half, cy + half, z0), (cx - half, cy + half, z0)])
    _find(root, "Blur").value = fx.catcher_blur(softness)
    _find(root, "Dark").value = min(max(darkness, 0.0), 1.0)
    return True
