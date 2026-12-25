# SPDX-License-Identifier: LGPL-2.1-or-later
"""B8 / AS-10: in-context (top-down) editing, the facade adapter.

A part is edited in place inside its assembly. Sibling geometry reaches it only
through a controlled reference (the CR-07 contract, applied to siblings of one
assembly): the host keeps a copy (a datum plane, or a set of curves) in its own
frame and a record of the source, the version held, and the update mode. A
source that disappears never takes the host's geometry with it.

    CAD.CONTEXT.REFERENCE    host part: reference a sibling face / datum plane / edges
    CAD.CONTEXT.SKETCH       host part: a reference to a sibling face plus a sketch attached to it
    CAD.CONTEXT.UPDATE       host part: re-read the siblings, honouring each link's mode
    CAD.CONTEXT.UPDATE_MODE  host part: automatic / manual / frozen
    CAD.CONTEXT.WHERE_USED   assembly: the references each part holds and who uses each sibling
    CAD.CONTEXT.REPAIR       host part: repoint a link at another sibling/face, or break it

Names: ``assembly`` is the native Assembly object; ``host`` and ``sibling`` are
occurrence (link) names in it. The records live on the host's *definition* (the
part the occurrence links), as one hidden string property, so every occurrence
shares them and they save with the document. A sketch made directly on a
sibling's face (CAD.SKETCH.CREATE with ``context_host``) is refused: it would
be an uncontrolled reference that bypasses everything above.
"""

from __future__ import annotations

from ..facade.envelope import OperationArtifact
from . import context_model as M
from .context_model import ContextRefusal

KINDS = M.KINDS
MODES = M.MODES
REPAIR_ACTIONS = M.REPAIR_ACTIONS


class _Gone(Exception):
    """A reference's source cannot be read; the message says which part is missing."""


# ------------------------------------------------------------------ plumbing


def _guard(op, fn):
    def run(ctx):
        try:
            fn(ctx)
        except ContextRefusal as exc:
            from .handlers import GeometryError  # noqa: PLC0415
            raise GeometryError(f"{op}: {exc}") from None
    run.__name__ = fn.__name__
    run.__doc__ = fn.__doc__
    return run


def _fc():
    from .handlers import _foamcad  # noqa: PLC0415
    return _foamcad()


def _doc(ctx):
    from .handlers import _doc as doc  # noqa: PLC0415
    return doc(ctx)


def _record(ctx, obj, created):
    from .handlers import _record as record  # noqa: PLC0415
    record(ctx, obj, created=created)


def _params(ctx):
    return ctx.command.params


def _require(ctx, key):
    value = _params(ctx).get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ContextRefusal(f"{key} is required")
    return value


def _as_list(value):
    if value is None:
        return None
    return [str(value)] if isinstance(value, str) else [str(v) for v in value]


def _assembly(doc, name):
    obj = doc.getObject(str(name))
    if obj is None or not obj.isDerivedFrom("Assembly::AssemblyObject"):
        raise ContextRefusal(f"{name!r} is not an assembly in {doc.Name!r}; pass assembly= (the native Assembly object)")
    return obj


def _occurrences(assembly):
    return {o.Name: o for o in getattr(assembly, "Group", ())
            if getattr(o, "TypeId", "") in ("App::Link", "Assembly::AssemblyLink")}


def _occurrence(assembly, name, role):
    from .assembly_scale import is_lightweight, lightweight_text  # noqa: PLC0415

    found = _occurrences(assembly)
    link = found.get(str(name))
    if link is None:
        have = ", ".join(sorted(found)) or "none"
        raise ContextRefusal(f"{role} {name!r} is not an occurrence in assembly {assembly.Name} (occurrences: {have})")
    if getattr(link, "LinkedObject", None) is None:
        raise ContextRefusal(f"{role} {name!r} links nothing")
    if role == "sibling" and is_lightweight(link):
        raise ContextRefusal(lightweight_text([link], "refer"))
    return link


def _world(ctx, link):
    from .assembly_operations import _world_placement  # noqa: PLC0415
    return _world_placement(ctx, link)


def _frame(ctx, link):
    """Placement of the assembly that holds ``link``: ``Part.getShape(link, ...)`` is expressed in it, not in the
    world, so a moved or turned assembly would put a copied face off by this placement."""
    return _world(ctx, link) * link.Placement.inverse()


def _inside(container, obj) -> bool:
    """True when *obj* is *container* or is held (at any depth) by it."""
    if obj is container:
        return True
    seen = set()
    owner = getattr(obj, "getParentGeoFeatureGroup", lambda: None)()
    while owner is not None and owner.Name not in seen:
        if owner is container:
            return True
        seen.add(owner.Name)
        owner = getattr(owner, "getParentGeoFeatureGroup", lambda: None)()
    return False


def _shape_objects(definition):
    """Shape-bearing objects held by a definition (itself when it has a shape).

    BUG-3152: a component (App::Part) only groups its children, so it is not one of the shapes; a Body is one
    shape (its tip), not its features as well.
    """
    out = []
    shape = getattr(definition, "Shape", None)
    if (getattr(definition, "TypeId", "") != "App::Part" and shape is not None and not shape.isNull()
            and (shape.Faces or shape.Edges)):
        out.append(definition)
    if getattr(definition, "TypeId", "") == "PartDesign::Body" and out:
        return out
    for child in getattr(definition, "Group", ()) or ():
        if getattr(child, "TypeId", "").startswith(("Sketcher::", "PartDesign::Plane", "Part::DatumPlane", "App::")):
            continue
        out.extend(_shape_objects(child))
    return out


# ------------------------------------------------------------------ the host part and its record


def _host_definition(link):
    """The part an occurrence links, when it can carry references (App::Part or Body in this document)."""
    from .assembly_scale import definition as shown  # noqa: PLC0415

    definition = shown(link)
    if definition is None:
        raise ContextRefusal(f"{link.Label}: its part is missing (the file was moved or deleted)")
    if definition.Document is not link.Document:
        from .linked_edit import file_label  # noqa: PLC0415
        raise ContextRefusal(f"{link.Label} shows part {definition.Label} of {file_label(definition.Document)}; Edit "
                             "in Context needs the part in this document. Use Open Part to edit it in its own file")
    if definition.TypeId not in ("App::Part", "PartDesign::Body"):
        raise ContextRefusal(f"{link.Name} links {definition.Name}, a {definition.TypeId}; in-context references "
                             f"live in a component (App::Part) or a Body. File it with CAD.COMPONENT.CREATE first")
    return definition


def _read_rows(definition) -> dict:
    return M.loads_store(getattr(definition, M.STORE_PROPERTY, "")) if M.STORE_PROPERTY in definition.PropertiesList \
        else {}


def _write_rows(ctx, definition, rows):
    if M.STORE_PROPERTY not in definition.PropertiesList:
        definition.addProperty("App::PropertyString", M.STORE_PROPERTY, "FoamCAD", "AS-10 in-context references")
        try:
            definition.setPropertyStatus(M.STORE_PROPERTY, "Hidden")
        except Exception:  # noqa: BLE001 - hiding is cosmetic
            pass
    setattr(definition, M.STORE_PROPERTY, M.dumps_store(rows))
    _record(ctx, definition, False)


def _all_rows(doc) -> dict:
    """{definition name: {link: row}} over every object of the document that holds references."""
    out = {}
    for obj in doc.Objects:
        if M.STORE_PROPERTY in getattr(obj, "PropertiesList", ()):
            rows = _read_rows(obj)
            if rows:
                out[obj.Name] = rows
    return out


# ------------------------------------------------------------------ reading a sibling


def _is_planar(face) -> bool:
    if type(face.Surface).__name__ == "Plane":
        return True
    try:
        return bool(face.isPlanar())
    except Exception:  # noqa: BLE001
        return False


def _fingerprint(face, sibling_rotation) -> dict:
    u0, u1, v0, v1 = face.ParameterRange
    normal = sibling_rotation.inverted().multVec(face.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1)))
    return {"surface": "Plane", "normal": M.rounded([normal.x, normal.y, normal.z]), "area": float(face.Area)}


def _source_object(doc, sibling_link, name):
    """The object inside the sibling's part the reference reads, or raises _Gone / ContextRefusal."""
    definition = sibling_link.LinkedObject
    if name:
        obj = doc.getObject(name)
        if obj is None:
            raise _Gone(f"object {name!r} no longer exists in the document")
        if not _inside(definition, obj):
            raise _Gone(f"object {name!r} is not part of {definition.Name}, the part {sibling_link.Name} links")
        return obj
    candidates = _shape_objects(definition)
    if len(candidates) != 1:
        have = ", ".join(c.Name for c in candidates) or "none"
        raise ContextRefusal(f"{sibling_link.Name} holds {len(candidates)} shapes; pass object= (one of: {have})")
    return candidates[0]


def _path(obj, definition, sub):
    if obj is not definition and not sub:
        return obj.Name + "."  # the object itself: without the dot the name is read as an element of the part
    return ".".join(p for p in ((obj.Name if obj is not definition else ""), sub) if p)


def _face_content(ctx, row, host_link, sibling_link, obj):
    import Part  # noqa: PLC0415
    FoamApp = _fc()
    definition = sibling_link.LinkedObject
    sub = row["subelements"][0]
    index = int(sub[4:])
    s_rot = _world(ctx, sibling_link).Rotation
    whole = Part.getShape(sibling_link, _path(obj, definition, ""), needSubElement=False).copy()
    whole.transformShape(_frame(ctx, sibling_link).toMatrix())
    faces = whole.Faces
    if not faces:
        raise _Gone(f"{obj.Name} has no faces")
    held = row.get("fingerprint")

    def fp(i):
        face = faces[i - 1]
        return _fingerprint(face, s_rot) if _is_planar(face) else {"surface": type(face.Surface).__name__}

    pick = {"index": index, "remapped": False, "note": ""}
    if held is None:
        if not 1 <= index <= len(faces):
            raise ContextRefusal(f"Face{index} does not exist on {obj.Name}; it has {len(faces)} face(s)")
        if not _is_planar(faces[index - 1]):
            raise ContextRefusal(f"{obj.Name}.Face{index} is a {type(faces[index - 1].Surface).__name__}, not planar; "
                                 f"pick a flat face (a plane is what a sketch needs)")
    else:
        here = {index: fp(index)} if 1 <= index <= len(faces) else {}
        pick = M.choose_face(held, index, here)
        if pick["index"] is None:
            pick = M.choose_face(held, index, {i: fp(i) for i in range(1, len(faces) + 1)})
        if pick["index"] is None:
            raise _Gone(pick["note"])
    face = faces[pick["index"] - 1]
    if not _is_planar(face):
        raise _Gone(f"{obj.Name}.Face{pick['index']} is no longer planar")
    u0, u1, v0, v1 = face.ParameterRange
    normal = face.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
    world = FoamApp.Placement(face.CenterOfMass, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), normal))
    local = _world(ctx, host_link).inverse() * world
    data = {"origin": M.rounded([local.Base.x, local.Base.y, local.Base.z]),
            "rotation": _canonical_q(local.Rotation.Q)}
    return {"version": M.digest(data), "data": data, "fingerprint": _fingerprint(face, s_rot),
            "subelements": [f"Face{pick['index']}"], "note": pick["note"], "remapped": pick["remapped"]}


def _canonical_q(q):
    q = [float(x) for x in q]
    for x in q:
        if abs(x) > 1e-9:
            if x < 0:
                q = [-v for v in q]
            break
    return M.rounded(q)


def _datum_content(ctx, row, host_link, sibling_link, obj):
    from .support_reference import DATUM_PLANE_TYPES  # noqa: PLC0415
    FoamApp = _fc()
    if obj.TypeId not in DATUM_PLANE_TYPES:
        raise ContextRefusal(f"{obj.Name} is a {obj.TypeId}, not a datum plane; reference a face (face_plane) instead")
    world = _world(ctx, sibling_link) * obj.Placement
    local = _world(ctx, host_link).inverse() * world
    data = {"origin": M.rounded([local.Base.x, local.Base.y, local.Base.z]),
            "rotation": _canonical_q(local.Rotation.Q)}
    return {"version": M.digest(data), "data": data, "fingerprint": None, "subelements": [], "note": "",
            "remapped": False}


def _edge_content(ctx, row, host_link, sibling_link, obj):
    import Part  # noqa: PLC0415
    definition = sibling_link.LinkedObject
    edges = []
    for sub in row["subelements"]:
        try:
            edge = Part.getShape(sibling_link, _path(obj, definition, sub), needSubElement=True).copy()
            edge.transformShape(_frame(ctx, sibling_link).toMatrix())
            edges.append(edge)
        except Exception:  # noqa: BLE001
            raise _Gone(f"{obj.Name}.{sub} does not exist any more") from None
    compound = Part.makeCompound([e.copy() for e in edges])
    inverse = _world(ctx, host_link).inverse()
    local = compound.copy()
    local.transformShape(inverse.toMatrix())
    basis = sorted([[e.Length, list(e.valueAt(e.FirstParameter)), list(e.valueAt(e.LastParameter))]
                    for e in local.Edges])
    return {"version": M.digest(basis), "data": {"brep": local.exportBrepToString(), "edges": len(local.Edges)},
            "fingerprint": None, "subelements": list(row["subelements"]), "note": "", "remapped": False}


def _content(ctx, doc, row):
    """Live content of a reference's source in the host frame. Raises _Gone with the reason."""
    assembly = doc.getObject(row["assembly"])
    if assembly is None or not assembly.isDerivedFrom("Assembly::AssemblyObject"):
        raise _Gone(f"assembly {row['assembly']!r} is no longer in the document")
    found = _occurrences(assembly)
    host_link = found.get(row["host"])
    if host_link is None:
        raise _Gone(f"host occurrence {row['host']!r} is no longer in {assembly.Name}")
    sibling_link = found.get(row["sibling"])
    if sibling_link is None:
        raise _Gone(f"sibling occurrence {row['sibling']!r} is no longer in {assembly.Name}")
    if getattr(sibling_link, "LinkedObject", None) is None:
        raise _Gone(f"sibling occurrence {row['sibling']!r} links nothing")
    from .assembly_scale import is_lightweight, lightweight_text  # noqa: PLC0415

    if is_lightweight(sibling_link):
        raise _Gone(lightweight_text([sibling_link], "refer"))
    if sibling_link.LinkedObject.Name != row.get("sibling_def"):
        raise _Gone(f"{row['sibling']} now links {sibling_link.LinkedObject.Name} (was {row.get('sibling_def')}); "
                    f"repoint the link or break it")
    obj = _source_object(doc, sibling_link, row.get("object", ""))
    reader = {"face_plane": _face_content, "datum_plane": _datum_content, "edge_set": _edge_content}[row["kind"]]
    out = reader(ctx, row, host_link, sibling_link, obj)
    out["object"] = obj.Name
    return out


# ------------------------------------------------------------------ writing the host's copy


def _make_local(ctx, doc, definition, row):
    """The object that holds the copy, created in the host part. Returns it."""
    name = row["object_local"]
    if row["kind"] == "edge_set":
        obj = doc.addObject("Part::Feature", name)
        definition.addObject(obj)
    elif definition.TypeId == "PartDesign::Body":
        obj = definition.newObject("PartDesign::Plane", name)
        obj.MapMode = "Deactivated"
    else:
        obj = doc.addObject("Part::DatumPlane", name)
        obj.MapMode = "Deactivated"
        definition.addObject(obj)
    obj.Label = name
    if row["kind"] != "edge_set" and hasattr(obj, "Visibility"):
        # BUG-2983: a datum plane is unbounded; shown, it put an infinite face into the part's and the
        # assembly's shape (volume 9.6e152). It is construction geometry: the sketch on it shows where it is.
        obj.Visibility = False
    return obj


def _apply(ctx, doc, row, content, obj):
    import Part  # noqa: PLC0415
    FoamApp = _fc()
    data = content["data"]
    if row["kind"] == "edge_set":
        shape = Part.Shape()
        shape.importBrepFromString(data["brep"])
        obj.Shape = shape
    else:
        obj.Placement = FoamApp.Placement(FoamApp.Vector(*data["origin"]), FoamApp.Rotation(*data["rotation"]))
    row["subelements"] = content["subelements"]
    row["fingerprint"] = content["fingerprint"]
    row["object"] = content["object"]


def _edges_of(doc):
    rows = _all_rows(doc)
    return lambda definition: sorted({r.get("sibling_def", "") for r in rows.get(definition, {}).values()})


# ------------------------------------------------------------------ operations


def _build_row(ctx, doc, assembly, params, local, mode):
    host_link = _occurrence(assembly, _require(ctx, "host"), "host")
    sibling_link = _occurrence(assembly, _require(ctx, "sibling"), "sibling")
    if sibling_link is host_link:
        raise ContextRefusal(f"{host_link.Name} cannot reference itself: pick a face of another occurrence "
                             f"(a part edited in place looks at its siblings)")
    definition = _host_definition(host_link)
    kind = M.check_kind(params.get("kind", "face_plane"))
    subelements = M.check_subelements(kind, params.get("subelement"))
    sibling_def = sibling_link.LinkedObject.Name
    chain = M.cycle_between(definition.Name, sibling_def, _edges_of(doc))
    if chain:
        raise ContextRefusal(M.cycle_message(definition.Name, chain, sibling_link.Name))
    row = {"local": local, "object_local": local, "assembly": assembly.Name, "host": host_link.Name,
           "host_def": definition.Name, "sibling": sibling_link.Name, "sibling_def": sibling_def,
           "object": str(params.get("object") or ""), "kind": kind, "subelements": subelements, "mode": mode,
           "state": "current", "note": "", "version": "", "fingerprint": None}
    return definition, row


def _create(ctx, params, force_kind=None):
    """Shared by REFERENCE and SKETCH. Returns (definition, row, object)."""
    from .layout_model import safe_object_name  # noqa: PLC0415
    doc = _doc(ctx)
    assembly = _assembly(doc, _require(ctx, "assembly"))
    mode = M.check_mode(params.get("mode", "automatic"))
    if force_kind:
        params = dict(params, kind=force_kind)
    sub = params.get("subelement")
    default = "Ctx_%s_%s" % (params.get("sibling", ""), (M._as_names(sub) or ["datum"])[0])
    local = safe_object_name(str(params.get("name") or default))
    definition, row = _build_row(ctx, doc, assembly, params, local, mode)
    rows = _read_rows(definition)
    if local in rows:
        raise ContextRefusal(f"{local!r} is already a context link of {definition.Name}; pass another name")
    if doc.getObject(local) is not None:
        raise ContextRefusal(f"the document already has an object named {local!r}; pass another name")
    # Read the source before creating anything: a refusal leaves the model as it was.
    try:
        content = _content(ctx, doc, row)
    except _Gone as exc:
        raise ContextRefusal(str(exc)) from None
    if row["kind"] == "edge_set" and definition.TypeId == "PartDesign::Body":
        raise ContextRefusal("an edge_set reference needs a component (App::Part) host: a Body cannot hold loose "
                             "curves. File the Body in a component with CAD.COMPONENT.CREATE, or reference a face")
    obj = _make_local(ctx, doc, definition, row)
    _apply(ctx, doc, row, content, obj)
    row["version"] = content["version"]
    row["note"] = content["note"]
    rows[local] = row
    _write_rows(ctx, definition, rows)
    _record(ctx, obj, True)
    return definition, row, obj


def reference(ctx) -> None:
    """CAD.CONTEXT.REFERENCE: copy a sibling's face plane / datum plane / edges into the host, under control."""
    params = _params(ctx)
    definition, row, obj = _create(ctx, params)
    from .handlers import _recompute  # noqa: PLC0415
    _recompute(ctx, obj)
    ctx.artifacts.append(OperationArtifact(kind="context_reference", payload=dict(
        row, object=obj.Name, definition=definition.Name, local_object=obj.Name)))


def sketch(ctx) -> None:
    """CAD.CONTEXT.SKETCH: the controlled way to sketch on a sibling's face: reference it, then sketch on the copy."""
    params = _params(ctx)
    asked = params.get("kind")
    if asked not in (None, "face_plane", "datum_plane"):
        # BUG-2912: an edge_set (or any other kind) was silently built as face_plane
        raise ContextRefusal(f"kind {asked!r} cannot carry a sketch: use face_plane (a sibling's planar face) or "
                             f"datum_plane; CAD.CONTEXT.REFERENCE makes an edge_set reference")
    kind = "datum_plane" if asked == "datum_plane" else "face_plane"
    definition, row, datum = _create(ctx, params, force_kind=kind)
    doc = _doc(ctx)
    name = str(params.get("sketch_name") or "Sketch")
    if definition.TypeId == "PartDesign::Body":
        sk = definition.newObject("Sketcher::SketchObject", name)
    else:
        sk = doc.addObject("Sketcher::SketchObject", name)
        definition.addObject(sk)
    sk.AttachmentSupport = [(datum, "")]
    sk.MapMode = "ObjectXY"
    from .handlers import _recompute  # noqa: PLC0415
    _recompute(ctx, sk)
    _record(ctx, sk, True)
    ctx.artifacts.append(OperationArtifact(kind="context_reference", payload=dict(
        row, object=datum.Name, definition=definition.Name, local_object=datum.Name, sketch=sk.Name)))


def _host(ctx, doc):
    assembly = _assembly(doc, _require(ctx, "assembly"))
    host_link = _occurrence(assembly, _require(ctx, "host"), "host")
    definition = _host_definition(host_link)
    return assembly, host_link, definition


def _targets(rows, names):
    if names is None:
        return sorted(rows)
    unknown = [n for n in names if n not in rows]
    if unknown:
        raise ContextRefusal(f"no context link named {', '.join(map(repr, unknown))} "
                             f"(links: {', '.join(sorted(rows)) or 'none'})")
    return list(dict.fromkeys(names))


def _state_of(ctx, doc, row, definition_name):
    """(state, content or None, reason) of one link now: "cycle", "missing" or "ok"."""
    sibling_def = row.get("sibling_def", "")
    chain = M.cycle_between(definition_name, sibling_def, _edges_of(doc)) if sibling_def else None
    if chain:
        return "cycle", None, M.cycle_message(definition_name, chain, row.get("sibling", ""))
    try:
        return "ok", _content(ctx, doc, row), ""
    except (_Gone, ContextRefusal) as exc:
        return "missing", None, str(exc)


def update(ctx) -> None:
    """CAD.CONTEXT.UPDATE: re-read the siblings; apply per mode. Naming links makes the update explicit."""
    doc = _doc(ctx)
    params = _params(ctx)
    _assembly_obj, _host_link, definition = _host(ctx, doc)
    names = _as_list(params.get("names"))
    force = bool(params.get("force", False))
    rows = _read_rows(definition)
    if not rows:
        raise ContextRefusal(f"{definition.Name} holds no in-context references")
    report, touched = [], []
    for local in _targets(rows, names):
        row = rows[local]
        found, content, reason = _state_of(ctx, doc, row, definition.Name)
        if found == "cycle":
            action, state, version = "keep", "cycle", None
        elif found == "missing":
            action, state, version = "keep", "missing", None
        else:
            version = content["version"]
            action, state = M.decide(row["mode"], row["version"], version, explicit=names is not None, force=force)
            reason = content["note"]
        if action == "apply":
            obj = doc.getObject(row["object_local"])
            if obj is None:
                action, state, reason = "keep", "missing", f"the local object {row['object_local']!r} was deleted"
            else:
                _apply(ctx, doc, row, content, obj)
                row["version"] = version
                touched.append(obj)
        if state == "frozen" and version is not None and version != row["version"]:
            reason = "frozen: the source has changed; unfreeze it (UPDATE_MODE) or update it with force=true"
        elif state == "stale":
            reason = "the source has changed; update this link explicitly"
        if state in ("missing", "cycle"):
            ctx.warnings.append(f"{local}: {reason}; the last good geometry is kept")
        row["state"], row["note"] = state, reason
        report.append({"link": local, "mode": row["mode"], "state": state, "applied": action == "apply",
                       "held_version": row["version"], "source_version": version, "note": reason})
    _write_rows(ctx, definition, rows)
    if touched:
        from .handlers import _recompute  # noqa: PLC0415
        for obj in touched:
            _record(ctx, obj, False)
        _recompute(ctx, touched[-1])
    ctx.artifacts.append(OperationArtifact(kind="context_update", payload={"report": report}))


def update_mode(ctx) -> None:
    """CAD.CONTEXT.UPDATE_MODE: automatic / manual / frozen on the named links (all when none are named)."""
    doc = _doc(ctx)
    params = _params(ctx)
    _a, _h, definition = _host(ctx, doc)
    mode = M.check_mode(_require(ctx, "mode"))
    rows = _read_rows(definition)
    if not rows:
        raise ContextRefusal(f"{definition.Name} holds no in-context references")
    names = _targets(rows, _as_list(params.get("names")))
    for local in names:
        rows[local]["mode"] = mode
        if mode == "frozen":
            rows[local]["state"] = "frozen"
    _write_rows(ctx, definition, rows)
    ctx.artifacts.append(OperationArtifact(kind="context_update_mode", payload={"links": names, "mode": mode}))


def where_used_report(ctx, doc, assembly_name=None) -> dict:
    """Every reference of the document with its live state, and who uses each sibling. Read-only."""
    all_rows = _all_rows(doc)
    references = []
    for definition_name in sorted(all_rows):
        for local, row in sorted(all_rows[definition_name].items()):
            if assembly_name and row["assembly"] != assembly_name:
                continue
            found, content, reason = _state_of(ctx, doc, row, definition_name)
            if found == "cycle":
                state, version = "cycle", None
            elif found == "missing":
                state, version = "missing", None
            else:
                version = content["version"]
                state = ("frozen" if row["mode"] == "frozen"
                         else "current" if version == row["version"] else "stale")
                reason = content["note"]
            references.append({
                "link": local, "host": row["host"], "host_definition": definition_name,
                "sibling": row["sibling"], "sibling_definition": row.get("sibling_def", ""),
                "object": row.get("object", ""), "subelements": row.get("subelements", []),
                "kind": row["kind"], "mode": row["mode"], "state": state, "held_version": row["version"],
                "source_version": version, "local_object": row["object_local"], "note": reason})
    used = {}
    for ref in references:
        used.setdefault(ref["sibling"], []).append(
            {"host_definition": ref["host_definition"], "link": ref["link"], "state": ref["state"]})
    return {"document": doc.Name, "assembly": assembly_name, "references": references, "used_by": used}


def where_used(ctx) -> None:
    """CAD.CONTEXT.WHERE_USED: the in-context references of the document and who uses each sibling."""
    doc = _doc(ctx)
    name = _params(ctx).get("assembly")
    if name:
        _assembly(doc, name)
    ctx.artifacts.append(OperationArtifact(kind="context_where_used",
                                           payload=where_used_report(ctx, doc, str(name) if name else None)))


def repair(ctx) -> None:
    """CAD.CONTEXT.REPAIR: repoint a link at another sibling / object / face, or break it (keeps the geometry)."""
    doc = _doc(ctx)
    params = _params(ctx)
    assembly, _host_link, definition = _host(ctx, doc)
    action = str(_require(ctx, "action")).strip().lower()
    if action not in REPAIR_ACTIONS:
        raise ContextRefusal(f"action {action!r} is not one of {', '.join(REPAIR_ACTIONS)}")
    local = str(_require(ctx, "name")).strip()
    rows = _read_rows(definition)
    if local not in rows:
        raise ContextRefusal(f"no context link named {local!r} (links: {', '.join(sorted(rows)) or 'none'})")
    row = rows[local]
    if action == "break":
        del rows[local]
        _write_rows(ctx, definition, rows)
        ctx.warnings.append(f"{local}: link broken; {row['object_local']} is now independent geometry and no longer "
                            f"follows {row['sibling']}")
        ctx.artifacts.append(OperationArtifact(kind="context_repair", payload={
            "link": local, "action": "break", "object": row["object_local"], "independent": True}))
        return
    new = dict(row)
    if params.get("sibling") is not None:
        link = _occurrence(assembly, params["sibling"], "sibling")
        if link.Name == row["host"]:
            raise ContextRefusal(f"{link.Name} cannot reference itself")
        new.update(sibling=link.Name, sibling_def=link.LinkedObject.Name)
        if params.get("object") is None:
            new["object"] = ""
    if params.get("object") is not None:
        new["object"] = str(params["object"])
    if params.get("subelement") is not None:
        new["subelements"] = M.check_subelements(row["kind"], params["subelement"])
    if new["sibling_def"] != row["sibling_def"] or new["sibling_def"] == definition.Name:
        # The new edge replaces the old one: look for a cycle without this row's own contribution.
        others = {n: r for n, r in rows.items() if n != local}
        edges = _all_rows(doc)
        edges[definition.Name] = others
        chain = M.cycle_between(definition.Name, new["sibling_def"],
                                lambda d: sorted({r.get("sibling_def", "") for r in edges.get(d, {}).values()}))
        if chain:
            raise ContextRefusal(M.cycle_message(definition.Name, chain, new["sibling"]))
    new["fingerprint"] = None          # a deliberate repoint: identity is re-established from the new pick
    try:
        content = _content(ctx, doc, new)
    except _Gone as exc:
        raise ContextRefusal(str(exc)) from None
    obj = doc.getObject(new["object_local"])
    if obj is None:
        raise ContextRefusal(f"the local object {new['object_local']!r} was deleted; break the link and reference again")
    _apply(ctx, doc, new, content, obj)
    new["version"], new["state"], new["note"] = content["version"], "current", content["note"]
    rows[local] = new
    _write_rows(ctx, definition, rows)
    _record(ctx, obj, False)
    from .handlers import _recompute  # noqa: PLC0415
    _recompute(ctx, obj)
    ctx.artifacts.append(OperationArtifact(kind="context_repair", payload={
        "link": local, "action": "repoint", "sibling": new["sibling"], "object": new["object"],
        "subelements": new["subelements"], "state": "current"}))


# ------------------------------------------------------------------ the sketch contract


def check_support_in_host(ctx, base, host) -> None:
    """CAD.SKETCH.CREATE / CAD.DATUM.CREATE with ``context_host``: the support must belong to the host part, else
    it is refused (``base`` None: only the host is checked, BUG-2829).

    A sketch attached straight to a sibling's face is an uncontrolled reference (no version, no mode,
    no cycle check, no where-used); the controlled route is CAD.CONTEXT.SKETCH.
    """
    from .handlers import GeometryError  # noqa: PLC0415
    op = ctx.command.command_id
    doc = _doc(ctx)
    name = _params(ctx).get("assembly")
    try:
        assembly = _assembly(doc, name) if name else next(
            a for a in doc.Objects if a.isDerivedFrom("Assembly::AssemblyObject")
            and str(host) in _occurrences(a))
        link = _occurrence(assembly, host, "context_host")
        definition = _host_definition(link)
    except (ContextRefusal, StopIteration) as exc:
        raise GeometryError(f"{op}: context_host {host!r}: {exc if str(exc) else 'no such occurrence'}") \
            from None
    if base is not None and not _inside(definition, base):
        raise GeometryError(
            f"{op}: {base.Name} belongs to another part, not to {definition.Name} (the part being "
            f"edited as {link.Name}). A reference to sibling geometry must be a controlled one: use "
            f"{'CAD.CONTEXT.REFERENCE' if op == 'CAD.DATUM.CREATE' else 'CAD.CONTEXT.SKETCH'} "
            f"(host={link.Name}, sibling=<occurrence>, subelement=FaceN)")


HANDLERS = {
    "CAD.CONTEXT.REFERENCE": _guard("CAD.CONTEXT.REFERENCE", reference),
    "CAD.CONTEXT.SKETCH": _guard("CAD.CONTEXT.SKETCH", sketch),
    "CAD.CONTEXT.UPDATE": _guard("CAD.CONTEXT.UPDATE", update),
    "CAD.CONTEXT.UPDATE_MODE": _guard("CAD.CONTEXT.UPDATE_MODE", update_mode),
    "CAD.CONTEXT.WHERE_USED": _guard("CAD.CONTEXT.WHERE_USED", where_used),
    "CAD.CONTEXT.REPAIR": _guard("CAD.CONTEXT.REPAIR", repair),
}
