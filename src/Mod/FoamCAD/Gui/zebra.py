# SPDX-License-Identifier: LGPL-2.1-or-later
"""Zebra / isophote display on Part shapes (SM-31). A view effect only.

`foamcad.cad.zebra` defines the stripe phase. This module evaluates it per
pixel in a GLSL fragment shader, put in front of each shape's face set, in the
face branch of the stock Part view provider (the separator that holds its
SoBrepFaceSet):

* for world axes, a texture rotation tied to the camera orientation (and
  tied again when the view replaces its camera node); the shader reads it as
  ``gl_TextureMatrix[0]`` to turn eye-space vectors into world ones;
* the shader program: the vertex stage hands on the eye-space position and
  normal, the fragment stage reflects the eye ray (zebra) or takes the normal
  (isophote) and shades the band, with the edge smoothed over one pixel.

Per-pixel evaluation matters: OpenGL's fixed-function texture-coordinate
generation works per vertex and interpolates, which bends the stripes at
every triangle edge and hides the very continuity the display is for.

Nothing in the document changes: no property is written and the shape, its
colours and its selection are untouched. Edges and vertices stay as they are,
and picking still reaches the face set underneath. Removing the group restores
the view exactly. Without GLSL support Coin skips the program and the faces
shade as usual.

BUG-4296: the sources carry no ``#version``, so they are GLSL 1.10, where a matrix cannot be built from another
matrix (``mat3(mat4)`` came in 1.20). NVIDIA's compiler accepts it; AMD's refuses the fragment stage, and the
zebra'd body drew black on the integrated Radeon. The world rotation is built from the matrix's columns instead.
"""

from __future__ import annotations

try:
    from foamcad.cad import zebra as stripes
except ImportError:  # pragma: no cover - flat import path
    import foamcad.cad.zebra as stripes  # type: ignore[no-redef]

try:
    from . import face_hide as _fh
    from . import doc_scoped as _ds
except ImportError:  # pragma: no cover - flat import path
    import face_hide as _fh  # type: ignore[no-redef]
    import doc_scoped as _ds  # type: ignore[no-redef]

_VERTEX = """
varying vec3 n_eye;
varying vec3 p_eye;
void main() {
    vec4 p = gl_ModelViewMatrix * gl_Vertex;
    p_eye = p.xyz / p.w;
    n_eye = gl_NormalMatrix * gl_Normal;
    gl_Position = ftransform();
}
"""

_FRAGMENT = """
uniform vec3 axis;
uniform vec3 across;
uniform vec3 centre;
uniform float stripes;
uniform float width;
uniform int isophote;
uniform int world;
varying vec3 n_eye;
varying vec3 p_eye;
void main() {
    vec3 n = normalize(n_eye);
    if (!gl_FrontFacing) n = -n;
    bool ortho = gl_ProjectionMatrix[3][3] > 0.5;
    vec3 ray = ortho ? vec3(0.0, 0.0, -1.0) : normalize(p_eye);
    vec3 d = isophote == 1 ? n : reflect(ray, n);
    if (world == 1) d = mat3(gl_TextureMatrix[0][0].xyz, gl_TextureMatrix[0][1].xyz, gl_TextureMatrix[0][2].xyz) * d;
    float angle = isophote == 1 ? acos(clamp(dot(d, axis), -1.0, 1.0))
                                : atan(dot(d, across), dot(d, centre));
    float phase = angle / 3.14159265 * stripes;
    float f = fract(phase);
    float w = clamp(fwidth(phase), 1e-4, 0.5);
    float dark = smoothstep(-w, w, f) * (1.0 - smoothstep(width - w, width + w, f))
               + smoothstep(1.0 - w, 1.0 + w, f);
    float level = mix(%.1f, %.1f, clamp(dark, 0.0, 1.0)) / 255.0;
    gl_FragColor = vec4(level, level, level, 1.0);
}
""" % (stripes.LIGHT, stripes.DARK)


def _program(opts):
    coin = _coin()
    vertex, fragment = coin.SoVertexShader(), coin.SoFragmentShader()
    for shader, source in ((vertex, _VERTEX), (fragment, _FRAGMENT)):
        shader.sourceType = coin.SoShaderObject.GLSL_PROGRAM
        shader.sourceProgram = source
    parameters = []
    for name, value in stripes.shader_parameters(opts).items():
        if isinstance(value, tuple):
            parameter = coin.SoShaderParameter3f()
            parameter.value = coin.SbVec3f(*value)
        elif isinstance(value, int):
            parameter = coin.SoShaderParameter1i()
            parameter.value = value
        else:
            parameter = coin.SoShaderParameter1f()
            parameter.value = value
        parameter.name = name
        parameters.append(parameter)
    fragment.parameter.setValues(0, len(parameters), parameters)
    program = coin.SoShaderProgram()
    program.shaderObject.setValues(0, 2, [vertex, fragment])
    return program


def _dropped(document_name, display):
    """The document closed or was replaced (BUG-2576): take the display out of the scene."""
    _fh.unwatch_mesh(("zebra", document_name))
    display.remove()


#: Document name -> the display the Zebra toggle keeps on; dropped when the document closes (BUG-2576).
_ACTIVE = _ds.KeyedStore(_dropped)


def _coin():
    from pivy import coin  # noqa: PLC0415

    return coin


def _face_branch(root):
    """(parent, face set) of the first SoBrepFaceSet under *root*, else (None, None)."""
    coin = _coin()
    face_type = coin.SoType.fromName("SoBrepFaceSet")
    if face_type.isBad():
        return None, None
    search = coin.SoSearchAction()
    search.setType(face_type)
    search.setInterest(coin.SoSearchAction.FIRST)
    search.apply(root)
    path = search.getPath()
    if path is None or path.getLength() < 2:
        return None, None
    return path.getNodeFromTail(1), path.getTail()


def shape_objects(document, names=None):
    """Objects of *document* whose view shows a Part face set (named ones only, if given)."""
    objects = []
    for obj in document.Objects:
        if names is not None and obj.Name not in names:
            continue
        view_object = getattr(obj, "ViewObject", None)
        root = getattr(view_object, "RootNode", None)
        if root is not None and _face_branch(root)[0] is not None:
            objects.append(obj)
    return objects


class ZebraDisplay:
    """One zebra/isophote effect on a set of objects; `remove` undoes it."""

    def __init__(self, view, objects, values=None):
        coin = _coin()
        self.options = stripes.options(values)
        self.view = view
        self.group = coin.SoGroup()
        self.group.setName("FoamCADZebra")
        self.rotation = None
        self.camera = None
        self.rebinds = 0
        if stripes.world_fixed(self.options):
            # Switching between orthographic and perspective replaces the
            # camera node, so every traversal checks which one the view has.
            follow = coin.SoCallback()
            follow.setCallback(self._follow_camera)
            self.rotation = coin.SoTexture3Transform()
            self._follow_camera()
            self.group.addChild(follow)
            self.group.addChild(self.rotation)
        self.group.addChild(_program(self.options))
        self.sites = []
        self.objects = []
        self.styles = []
        for obj in objects:
            parent, face_set = _face_branch(obj.ViewObject.RootNode)
            if parent is None:
                continue
            # M7 D-B044-4: the picked body stays selected while the panel is open; its whole-body highlight
            # covered the stripes. The scene node draws a box instead (not the SelectionStyle property, which
            # would modify the document); `remove` puts it back.
            getter = getattr(obj.ViewObject.RootNode, "getField", None)
            field = getter("selectionStyle") if getter is not None else None
            if field is not None:
                self.styles.append((field, field.get()))
                field.set("Box")
            # BUG-2576: path nodes carry no reference of their own; hold them while the display points at them
            self.sites.append((_ds.hold(parent), _ds.hold(face_set)))
            self.objects.append(obj.Name)
        self.attach()

    def _follow_camera(self, _data=None, _action=None):
        """Bind the texture rotation to the view's current camera node."""
        try:
            camera = self.view.getCameraNode()
        except RuntimeError:  # the view closed (BUG-2576): keep the last binding
            return
        if self.camera is not None and int(camera.this) == self.camera:
            return
        self.rotation.rotation.connectFrom(camera.orientation)
        self.camera = int(camera.this)
        self.rebinds += 1

    def attach(self):
        """Put the group in front of each face set (again, after `detach`)."""
        for parent, face_set in self.sites:
            if parent.findChild(self.group) < 0 and parent.findChild(face_set) >= 0:
                parent.insertChild(self.group, parent.findChild(face_set))

    def mesh_rebuilt(self, obj) -> bool:
        """The view provider swapped in a new mesh for the object (PLAN-019 P4): follow its face set if that moved.

        The effect is a shader in front of the face set and holds no mesh data, so a swap that keeps the face set
        node (the usual case) needs nothing. If the branch was rebuilt, the group is put in front of the new one.
        """
        if obj.Name not in self.objects or _fh.mesh_stale(getattr(obj, "ViewObject", None)):
            return False
        index = self.objects.index(obj.Name)
        if index >= len(self.sites):
            return False
        parent, face_set = _face_branch(obj.ViewObject.RootNode)
        old_parent, old_face_set = self.sites[index]
        if parent is None or (parent is old_parent and face_set is old_face_set and parent.findChild(self.group) >= 0):
            return False
        at = old_parent.findChild(self.group)
        if at >= 0:
            old_parent.removeChild(at)
        self.sites[index] = (_ds.hold(parent), _ds.hold(face_set))
        _ds.release(old_parent, old_face_set)
        self.attach()
        return True

    def detach(self):
        """Take the group out of the scene; `attach` puts it back.

        Two displays must not share a face branch: the texture rotation of the
        first would still turn the second's coordinates.
        """
        for parent, _face_set in self.sites:
            at = parent.findChild(self.group)
            if at >= 0:
                parent.removeChild(at)

    def remove(self):
        self.detach()
        for field, old in getattr(self, "styles", ()):
            try:
                field.set(old)
            except Exception:  # noqa: BLE001 - the view provider is gone with its document
                pass
        self.styles = []
        sites, self.sites = self.sites, []
        for parent, face_set in sites:
            _ds.release(parent, face_set)
        if self.rotation is not None:
            self.rotation.rotation.disconnect()


def active(document_name: str) -> bool:
    return document_name in _ACTIVE


def show(document, view, objects, values=None) -> ZebraDisplay:
    """Replace this document's kept zebra display with a new one (and take off its curvature map: BUG-3761)."""
    clear(document.Name)
    try:
        from . import curvature_map as _curvature_map
    except ImportError:  # pragma: no cover - flat import path
        import curvature_map as _curvature_map  # type: ignore[no-redef]
    _curvature_map.clear(document.Name)
    display = ZebraDisplay(view, objects, values)
    _ACTIVE[document.Name] = display
    _fh.watch_mesh_objects(("zebra", document.Name), document.Name, display.mesh_rebuilt)
    return display


def kept(document_name: str):
    """The display the Zebra toggle keeps on for this document, or None."""
    return _ACTIVE.get(document_name)


def clear(document_name: str) -> bool:
    display = _ACTIVE.pop(document_name, None)
    if display is None:
        return False
    _fh.unwatch_mesh(("zebra", document_name))
    display.remove()
    return True
