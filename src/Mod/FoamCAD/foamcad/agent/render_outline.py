# SPDX-License-Identifier: LGPL-2.1-or-later
"""geometry_render_outline: the built model's outline from calibrated cameras, read-only.

The document side of `foamcad.cad.outline`: which objects (default every visible top-level solid), their
tessellation (MeshPart, linear + angular deflection) made once per call for all cameras and cached per
(document, revision, objects, deflection, values), and `values` rendered on a disposable copy of the document
(`facade.preview.isolated_facade`, as workflow_preview), so the document and its revision never change.
"""

from __future__ import annotations

import math
import os
import time
import uuid
from collections import OrderedDict

from .errors import CadApiError, ErrorCode

#: Default angular deflection (radians): FoamCAD's own clamp for display tessellation.
DEFAULT_ANGULAR = 0.1
#: Default linear deflection as a share of the rendered objects' bounding-box diagonal.
DEFAULT_LINEAR_SHARE = 1.0 / 2000.0
_CACHE_SIZE = 8
_cache: "OrderedDict[tuple, tuple]" = OrderedDict()
_UNITS = {"length": "mm", "angle": "deg", "area": "mm2", "volume": "mm3"}


def _invalid(message: str) -> CadApiError:
    return CadApiError(ErrorCode.INVALID_INPUT, f"geometry_render_outline: {message}")


def validate(args: dict) -> dict:
    """Check the request before any document work; returns the parsed form."""
    from ..cad import outline

    try:
        cameras = outline.parse_cameras(args.get("cameras"))
        linear, angular = outline.parse_tessellation(args.get("tessellation"))
    except outline.OutlineError as exc:
        raise _invalid(str(exc)) from None
    output = args.get("output", "both")
    if output not in outline.OUTPUTS:
        raise _invalid(f"output must be one of {list(outline.OUTPUTS)}")
    objects = args.get("objects")
    if objects is not None and (not isinstance(objects, list) or not objects
                                or not all(isinstance(n, str) and n.strip() for n in objects)):
        raise _invalid("objects must name one or more objects (omit it for every visible solid)")
    values = args.get("values") or {}
    if not isinstance(values, dict) or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values.values()):
        raise _invalid("values must be {parameter: number}")
    directory = args.get("directory")
    if directory is not None and not (isinstance(directory, str) and os.path.isabs(directory)):
        raise _invalid("directory must be an absolute path")
    pixels = sum(c.width * c.height for c in cameras)
    if pixels > 64 * 1024 * 1024:
        raise _invalid(f"the cameras ask for {pixels} pixels in all; at most 67108864 per call")
    return {"cameras": cameras, "output": output, "objects": objects, "values": values, "linear": linear,
            "angular": angular, "directory": directory, "depth": bool(args.get("depth")),
            "normals": bool(args.get("normals"))}


def _default_objects(document) -> list[str]:
    from ..facade.dispatch import top_level_objects
    from .handoff import _is_folder

    names = []
    for obj in top_level_objects(document):
        shape = getattr(obj, "Shape", None)
        if (getattr(obj, "Visibility", True) and shape is not None and not shape.isNull() and shape.Solids
                and not _is_folder(obj)):
            names.append(obj.Name)
    return names


def _tessellate(document, names, linear, angular):
    """(vertices (N, 3), triangles (M, 3), objects, linear, angular) of the named objects in world mm."""
    import MeshPart
    import numpy as np

    from ..cad.camera_ops import _bounds, _visible_shapes
    from ..cad.handlers import GeometryError

    try:
        shapes = _visible_shapes(document, names)
    except GeometryError as exc:
        raise CadApiError(ErrorCode.MISSING_REFERENCE, f"geometry_render_outline: {exc}") from None
    if not shapes:
        raise _invalid("none of the objects has faces to draw" if names else "the document has no visible solid")
    if linear is None:
        box = _bounds(shapes)
        linear = max(math.dist(box[:3], box[3:]) * DEFAULT_LINEAR_SHARE, 1e-3)
    angular = DEFAULT_ANGULAR if angular is None else angular
    vertices, triangles, offset = [], [], 0
    for _obj, shape in shapes:
        # A copy: meshing must not replace the document shape's own (display) triangulation.
        mesh = MeshPart.meshFromShape(Shape=shape.copy(), LinearDeflection=linear, AngularDeflection=angular,
                                      Relative=False)
        points, facets = mesh.Topology
        if not facets:
            continue
        vertices.append(np.array([(p.x, p.y, p.z) for p in points], dtype=float))
        triangles.append(np.array(facets, dtype=np.int64) + offset)
        offset += len(points)
    if not triangles:
        raise _invalid("the objects gave no triangles")
    return np.concatenate(vertices), np.concatenate(triangles), [o.Name for o, _s in shapes], linear, angular


def _numbers_to_values(facade, values: dict) -> dict:
    """{name: number} -> {name: Quantity} in each parameter's canonical unit (mm, deg, mm2, mm3, none)."""
    from ..facade import Quantity
    from ..param.handlers import _find
    from ..param.registry import registry_of

    registry = registry_of(facade._regions)
    known = sorted(p.export_name for p in registry.parameters.values()) if registry is not None else []
    out = {}
    for name, number in values.items():
        parameter = _find(registry, str(name)) if registry is not None else None
        if parameter is None:
            raise CadApiError(ErrorCode.MISSING_REFERENCE,
                              f"geometry_render_outline: no parameter {name!r}; known: {known}")
        out[name] = Quantity(float(number), _UNITS.get(parameter.dimension, ""))
    return out


def _mesh(facade, request):
    """The cached or fresh tessellation for this request; (mesh tuple, cached?)."""
    document = facade.document
    if document is None:
        raise _invalid("there is no document to render")
    values = request["values"]
    names = request["objects"]
    key = (document.Name, str(facade.head), tuple(names) if names else None, request["linear"],
           request["angular"], tuple(sorted(values.items())))
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key], True
    if values:
        from ..facade import Actor, Command, Source
        from ..facade.preview import isolated_facade

        quantities = _numbers_to_values(facade, values)
        with isolated_facade(facade) as clone:
            result = clone.execute(Command(command_id="PARAM.REGENERATE", actor=Actor.AGENT, source=Source.API,
                                           expected_revision=clone.head, idempotency_key=str(uuid.uuid4()),
                                           params={"values": quantities}))
            if not result.succeeded:
                raise _invalid(f"values {values} do not build: {result.message or result.status.value}")
            mesh = _tessellate(clone.document, names or _default_objects(clone.document), request["linear"],
                               request["angular"])
    else:
        mesh = _tessellate(document, names or _default_objects(document), request["linear"], request["angular"])
    _cache[key] = mesh
    while len(_cache) > _CACHE_SIZE:
        _cache.popitem(last=False)
    return mesh, False


def render_outline(facade, args: dict) -> dict:
    """The geometry_render_outline result for `args` on `facade`'s document (see the MCP tool reference)."""
    from ..cad import outline

    request = validate(args)
    revision = str(facade.head)
    started = time.perf_counter()
    (vertices, triangles, names, linear, angular), cached = _mesh(facade, request)
    tessellated = time.perf_counter()
    write = None
    if request["directory"]:
        directory = request["directory"]
        os.makedirs(directory, exist_ok=True)

        def write(index, kind, payload):
            import numpy as np

            path = os.path.join(directory, f"camera{index}_{kind}.{'png' if kind == 'mask' else 'npy'}")
            if kind == "mask":
                with open(path, "wb") as handle:
                    handle.write(payload)
            else:
                np.save(path, np.asarray(payload, dtype="<f4"))
            return path

    views = outline.render_views(vertices, triangles, request["cameras"], output=request["output"],
                                 depth=request["depth"], normals=request["normals"], write=write)
    for view in views:
        view["revision"] = revision
    if str(facade.head) != revision:  # read-only: nothing here may move the document
        raise CadApiError(ErrorCode.INTERNAL_FAILURE, "geometry_render_outline changed the document revision")
    done = time.perf_counter()
    return {"revision": revision, "objects": names, "values": request["values"],
            "tessellation": {"linear": linear, "angular": angular, "triangles": int(len(triangles)),
                             "cached": cached},
            "convention": "x = K (R X + t), X world mm; camera looks along +z (x right, y down); "
                          "pixel (i, j) centred at (u, v) = (i, j), image y down",
            "cameras": views,
            "timing": {"tessellate_s": round(tessellated - started, 4), "render_s": round(done - tessellated, 4),
                       "total_s": round(done - started, 4)}}
