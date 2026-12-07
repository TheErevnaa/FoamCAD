# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica (screen-space ambient occlusion, modified for FoamCAD)
"""Screen-space ambient occlusion for the 3D view, built from stock Coin nodes.

Three passes, all driven by Coin (no direct OpenGL calls):

1. *depth* -- the model is rendered into a floating-point texture with a shader writing the eye-space
   depth of every pixel;
2. *occlusion* -- a full-screen quad computes the occlusion from that depth ("Scalable Ambient
   Obscurance" sampling, McGuire et al. 2012);
3. *composite* -- a full-screen quad blurs the occlusion (depth aware) and darkens the picture with it.

The quads are emitted in clip space and the shaders read the projection of the view's own camera
from ``gl_ProjectionMatrix``, so one code path serves orthographic and perspective views. The model is
drawn once more per frame: the effect is opt-in per document and pauses while the view is navigated.

Objects shown see-through are left out of the depth pass (scene parity row AO08), so a glass
pane neither darkens what is behind it nor gets occlusion of its own. A Transparency change reaches the
pass at the rig's next poll (``rig.WATCH_INTERVAL_MS``). What the depth pass does draw is drawn opaque:
transparency is forced off in it, so nothing is queued for a later transparency pass (see below).

Crash to avoid: a scene texture renders its scene with the view's own render action. Nodes that
queue a path for the end of the frame (selection on top, annotations, transparent objects) would
queue it from inside the depth pass, rooted at our node; Coin later replays it from the wrong root.
So the depth pass holds only the view provider roots, transparency is forced off in it, and the whole
effect sits in an ``SoAnnotation`` (drawn in the end-of-frame phase, where nodes draw directly).

FoamCAD places it right after the model slot, before the overlays FoamCAD adds later: handles and
labels drawn as annotations after it are not darkened.
"""

from __future__ import annotations

from foamcad.scene import fx

from . import nodes

ROOT_NAME = "FoamCADAO"
SWITCH_NAME = ROOT_NAME + "Switch"
MAX_TEXTURE = 8192   # SoSceneTexture2 sizes are 16 bit

DEPTH_VERTEX = """#version 120
varying float fx_depth;
void main() {
    vec4 eye = gl_ModelViewMatrix * gl_Vertex;
    fx_depth = -eye.z;
    gl_ClipVertex = eye;            // keep the view's clipping planes working
    gl_Position = ftransform();
}
"""

DEPTH_FRAGMENT = """#version 120
varying float fx_depth;
void main() {
    gl_FragColor = vec4(fx_depth, 0.0, 0.0, 1.0);   // alpha 0 = background
}
"""

QUAD_VERTEX = """#version 120
varying vec2 fx_uv;
void main() {
    fx_uv = gl_Vertex.xy * 0.5 + 0.5;
    gl_Position = vec4(gl_Vertex.xy, 0.0, 1.0);
}
"""

OCCLUSION_FRAGMENT = """#version 120
#define DT_SAMPLES %(samples)d
#define DT_TURNS %(turns)d.0
uniform sampler2D fx_depthTex;
uniform vec2 fx_texel;        // size of a depth texel in uv
uniform float fx_radius;      // world units
uniform float fx_intensity;
varying vec2 fx_uv;

// eye space position of the surface seen at uv; valid = 0 on the background
vec3 positionAt(vec2 uv, out float valid) {
    // read texel centers only: a filtered sample across a silhouette would
    // blend the depths of two unrelated surfaces (or of the background)
    // (the small offset keeps the choice stable when uv falls exactly between
    // two texels, as it does in the half resolution occlusion pass)
    uv = (floor(uv / fx_texel + 0.01) + 0.5) * fx_texel;
    vec4 s = texture2D(fx_depthTex, uv);
    valid = step(0.99, s.a);
    float ze = -s.r;
    float wc = gl_ProjectionMatrix[2][3] * ze + gl_ProjectionMatrix[3][3];
    vec2 ndc = uv * 2.0 - 1.0;
    float xe = (ndc.x * wc - gl_ProjectionMatrix[2][0] * ze - gl_ProjectionMatrix[3][0]) / gl_ProjectionMatrix[0][0];
    float ye = (ndc.y * wc - gl_ProjectionMatrix[2][1] * ze - gl_ProjectionMatrix[3][1]) / gl_ProjectionMatrix[1][1];
    return vec3(xe, ye, ze);
}

void main() {
    float valid;
    vec3 C = positionAt(fx_uv, valid);
    if (valid < 0.5) { gl_FragColor = vec4(1.0); return; }

    // surface normal from the depth neighbours, taking on each axis the side
    // with the smaller depth step so that silhouettes do not bend it
    float vl, vr, vd, vu;
    vec3 L = positionAt(fx_uv - vec2(fx_texel.x, 0.0), vl);
    vec3 R = positionAt(fx_uv + vec2(fx_texel.x, 0.0), vr);
    vec3 D = positionAt(fx_uv - vec2(0.0, fx_texel.y), vd);
    vec3 U = positionAt(fx_uv + vec2(0.0, fx_texel.y), vu);
    vec3 dx = (vr > 0.5 && (vl < 0.5 || abs(R.z - C.z) < abs(C.z - L.z))) ? R - C : C - L;
    vec3 dy = (vu > 0.5 && (vd < 0.5 || abs(U.z - C.z) < abs(C.z - D.z))) ? U - C : C - D;
    vec3 n = normalize(cross(dx, dy));
    if (n.z < 0.0) n = -n;

    // radius of the sampling disc in uv
    float wc = gl_ProjectionMatrix[2][3] * C.z + gl_ProjectionMatrix[3][3];
    vec2 ruv = fx_radius * 0.5 * vec2(gl_ProjectionMatrix[0][0], gl_ProjectionMatrix[1][1]) / max(wc, 1e-6);
    // Seen from very close the disc would cover half the screen, far too much
    // for the few samples taken: shrink the radius instead (limit: 8%% of the view).
    float scale = min(1.0, 0.08 / max(ruv.x, ruv.y));
    ruv *= scale;
    if (max(ruv.x / fx_texel.x, ruv.y / fx_texel.y) < 1.5) { gl_FragColor = vec4(1.0); return; }

    float R2 = fx_radius * fx_radius * scale * scale;
    float bias = 0.02 * fx_radius * scale + 0.0005 * abs(C.z);
    // per pixel rotation of the sampling spiral, repeating every 4x4 pixels:
    // exactly what the 4x4 blur of the composite pass averages away
    vec2 cell = mod(floor(gl_FragCoord.xy), 4.0);
    float spin = 6.2831853 * mod((cell.x * 4.0 + cell.y) * 7.0, 16.0) / 16.0;

    float sum = 0.0;
    for (int i = 0; i < DT_SAMPLES; i++) {
        float a = (float(i) + 0.5) / float(DT_SAMPLES);
        float angle = a * DT_TURNS * 6.2831853 + spin;
        float qv;
        vec3 Q = positionAt(fx_uv + a * vec2(cos(angle), sin(angle)) * ruv, qv);
        vec3 v = Q - C;
        float vv = dot(v, v);
        float vn = dot(v, n);
        float f = max(R2 - vv, 0.0);
        sum += qv * f * f * f * max((vn - bias) / (vv + 1e-4 * R2), 0.0);
    }
    // sum has the dimension length^5: dividing by radius^5 makes the result independent of the model size
    float occlusion = sum * 2.0 * sqrt(R2) / (R2 * R2 * R2 * float(DT_SAMPLES));
    float visibility = clamp(1.0 - fx_intensity * occlusion, 0.0, 1.0);
    gl_FragColor = vec4(visibility, visibility, visibility, 1.0);
}
"""

COMPOSITE_FRAGMENT = """#version 120
uniform sampler2D fx_aoTex;
uniform sampler2D fx_depthTex;
uniform vec2 fx_aoTexel;
uniform float fx_radius;
varying vec2 fx_uv;

void main() {
    vec4 center = texture2D(fx_depthTex, fx_uv);
    if (center.a < 0.5) discard;
    float sum = 0.0;
    float weight = 0.0;
    for (int x = -2; x < 2; x++) {
        for (int y = -2; y < 2; y++) {
            vec2 uv = fx_uv + (vec2(float(x), float(y)) + 0.5) * fx_aoTexel;
            vec4 d = texture2D(fx_depthTex, uv);
            float w = d.a * max(0.0, 1.0 - abs(d.r - center.r) / fx_radius) + 1e-4;
            // stay inside the texture: its border reads as "fully occluded"
            vec2 inside = clamp(uv, 0.5 * fx_aoTexel, 1.0 - 0.5 * fx_aoTexel);
            sum += w * texture2D(fx_aoTex, inside).r;
            weight += w;
        }
    }
    // black, blended over the picture: result = picture * visibility
    gl_FragColor = vec4(0.0, 0.0, 0.0, 1.0 - sum / weight);
}
"""


_NEEDED = ("SoSceneTexture2", "SoShaderProgram", "SoFragmentShader", "SoVertexShader", "SoShaderParameter1f",
           "SoShaderParameter2f", "SoShaderParameter1i", "SoTextureUnit", "SoDepthBuffer", "SoTransparencyType")


def available() -> bool:
    c = nodes.coin()
    return all(hasattr(c, name) for name in _NEEDED) and hasattr(c.SoSceneTexture2, "RGBA32F")


def signature(width, height, camera, scene, radius, intensity, quality) -> str:
    """Everything the node tree depends on; a different signature means rebuild."""
    return "%dx%d|%x|%x|%.6g|%.4g|%s" % (width, height, nodes.node_address(camera), nodes.node_address(scene),
                                          radius, intensity, quality)


def current_signature(root):
    info = nodes.find_child(root, ROOT_NAME + "Info")
    return info.string.getValue().getString() if info is not None else None


def program(vertex, fragment, parameters):
    c = nodes.coin()
    vs = c.SoVertexShader()
    vs.sourceType = c.SoShaderObject.GLSL_PROGRAM
    vs.sourceProgram = vertex
    fs = c.SoFragmentShader()
    fs.sourceType = c.SoShaderObject.GLSL_PROGRAM
    fs.sourceProgram = fragment
    for i, parameter in enumerate(parameters):
        fs.parameter.set1Value(i, parameter)
    shader = c.SoShaderProgram()
    shader.shaderObject.set1Value(0, vs)
    shader.shaderObject.set1Value(1, fs)
    return shader


def float_parameter(name, value):
    p = nodes.coin().SoShaderParameter1f()
    p.name = name
    p.value = float(value)
    return p


def _vec2(name, x, y):
    c = nodes.coin()
    p = c.SoShaderParameter2f()
    p.name = name
    p.value = c.SbVec2f(float(x), float(y))
    return p


def sampler(name, unit_index):
    p = nodes.coin().SoShaderParameter1i()
    p.name = name
    p.value = int(unit_index)
    return p


def _quad():
    c = nodes.coin()
    coords = c.SoCoordinate3()
    coords.point.setValues(0, 4, [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)])
    face = c.SoFaceSet()
    face.numVertices.setValue(4)
    group = c.SoGroup()
    group.addChild(coords)
    group.addChild(face)
    return group


def depth(enabled):
    """Depth test/write switch. A scene texture renders (and clears) its buffers with the depth settings in force
    where it sits: with writing off its depth buffer is never cleared and nothing is drawn. So the "off" node of a
    quad always comes after the texture nodes that quad uses."""
    node = nodes.coin().SoDepthBuffer()
    node.test = enabled
    node.write = enabled
    return node


def hide_lines():
    """Keeps edges out of the depth pass (they sit slightly in front of the faces and would show as dark specks):
    an all-zero line pattern forced on everything below."""
    style = nodes.coin().SoDrawStyle()
    style.linePattern = 0
    for name in ("style", "pointSize", "lineWidth"):
        style.getField(name).setIgnored(True)
    style.setOverride(True)
    return style


def _no_transparency():
    c = nodes.coin()
    node = c.SoTransparencyType()
    node.value = c.SoTransparencyType.NONE
    node.setOverride(True)
    return node


def texture(width, height, texture_type, scene):
    c = nodes.coin()
    tex = c.SoSceneTexture2()
    tex.size = c.SbVec2s(int(width), int(height))
    tex.type = texture_type
    tex.backgroundColor = c.SbVec4f(0, 0, 0, 0)
    tex.transparencyFunction = c.SoSceneTexture2.NONE
    tex.wrapS = c.SoSceneTexture2.CLAMP
    tex.wrapT = c.SoSceneTexture2.CLAMP
    tex.scene = scene
    return tex


def unit(index):
    node = nodes.coin().SoTextureUnit()
    node.unit = index
    return node


def overlay_body(parent):
    """Unpickable, unlit, filled, blended black: what both the AO composite and the catcher draw with."""
    c = nodes.coin()
    pick = c.SoPickStyle()
    pick.style = c.SoPickStyle.UNPICKABLE
    parent.addChild(pick)
    light_model = c.SoLightModel()
    light_model.model = c.SoLightModel.BASE_COLOR
    parent.addChild(light_model)
    draw_style = c.SoDrawStyle()
    draw_style.style = c.SoDrawStyle.FILLED
    parent.addChild(draw_style)
    blend = c.SoTransparencyType()
    blend.value = c.SoTransparencyType.BLEND
    parent.addChild(blend)
    material = c.SoMaterial()
    material.diffuseColor = (0, 0, 0)
    material.transparency = 0.5         # only there to make Coin enable blending
    parent.addChild(material)


def build(width, height, camera, scene, radius, intensity, quality):
    """The effect's node tree, to sit right after the model slot of the view."""
    c = nodes.coin()
    samples, _scale, turns = fx.AO_QUALITY.get(quality, fx.AO_QUALITY[fx.DEFAULT_QUALITY])
    (width, height), (ao_w, ao_h) = fx.ao_texture_sizes(width, height, quality, MAX_TEXTURE)

    # pass 1: eye depth of the model, through the view's own camera
    depth_scene = c.SoSeparator()
    # off then on: SoAnnotation switches depth testing off behind Coin's back; a change of value makes Coin
    # switch it on again for real
    depth_scene.addChild(depth(False))
    depth_scene.addChild(depth(True))
    depth_scene.addChild(_no_transparency())
    depth_scene.addChild(camera)
    depth_scene.addChild(hide_lines())
    depth_scene.addChild(program(DEPTH_VERTEX, DEPTH_FRAGMENT, []))
    depth_scene.addChild(scene)
    depth_tex = texture(width, height, c.SoSceneTexture2.RGBA32F, depth_scene)

    # pass 2: occlusion; the camera is there only to load its projection matrix
    ao_scene = c.SoSeparator()
    ao_scene.addChild(camera)
    ao_scene.addChild(unit(0))
    ao_scene.addChild(depth_tex)
    ao_scene.addChild(depth(False))    # only after the texture: see depth()
    ao_scene.addChild(program(QUAD_VERTEX, OCCLUSION_FRAGMENT % {"samples": samples, "turns": turns},
                              [sampler("fx_depthTex", 0), _vec2("fx_texel", 1.0 / width, 1.0 / height),
                               float_parameter("fx_radius", radius), float_parameter("fx_intensity", intensity)]))
    ao_scene.addChild(_quad())
    ao_tex = texture(ao_w, ao_h, c.SoSceneTexture2.RGBA8, ao_scene)

    # pass 3: composite over the picture
    root = c.SoAnnotation()
    root.setName(ROOT_NAME)
    root.renderCulling = c.SoSeparator.OFF
    root.pickCulling = c.SoSeparator.OFF
    info = c.SoInfo()
    info.setName(ROOT_NAME + "Info")
    info.string = signature(width, height, camera, scene, radius, intensity, quality)
    root.addChild(info)

    switch = c.SoSwitch()               # off while the view is navigated (navigation.py)
    switch.setName(SWITCH_NAME)
    switch.whichChild = c.SO_SWITCH_ALL
    root.addChild(switch)
    body = nodes.skip_bounding_group()  # keep the quad out of "fit all"
    switch.addChild(body)
    overlay_body(body)
    body.addChild(unit(1))
    body.addChild(depth_tex)
    body.addChild(unit(0))
    body.addChild(ao_tex)
    body.addChild(depth(False))         # only after the textures: see depth()
    body.addChild(program(QUAD_VERTEX, COMPOSITE_FRAGMENT,
                          [sampler("fx_aoTex", 0), sampler("fx_depthTex", 1),
                           _vec2("fx_aoTexel", 1.0 / ao_w, 1.0 / ao_h), float_parameter("fx_radius", radius)]))
    body.addChild(_quad())
    return root


def set_paused(root, paused: bool) -> None:
    switch = nodes.find_child(root, SWITCH_NAME) if root is not None else None
    if switch is None:
        return
    c = nodes.coin()
    wanted = c.SO_SWITCH_NONE if paused else c.SO_SWITCH_ALL
    if switch.whichChild.getValue() != wanted:
        switch.whichChild.setValue(wanted)
