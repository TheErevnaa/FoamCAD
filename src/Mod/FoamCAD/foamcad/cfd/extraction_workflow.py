# SPDX-License-Identifier: LGPL-2.1-or-later
"""One governed cap, optional naming, and internal extraction operation.

The Facade owns the document transaction, semantic snapshot, revision and
dry-run rollback. Calling these handlers inside one context makes preview and
commit describe the same complete operation, with one undo unit.
"""

from dataclasses import replace

from ..prep.diagnose import _free_edges
from ..cad.partdesign import world_shape
from ..prep.handlers import _opening_cap_artifact, cap_opening
from ..prep.policy import tolerance_from_params
from ..naming.handlers import surface_create
from .handlers import GeometryError, extract_internal
from .internal import opening_plug


def _stage(ctx, operation_id, params, handler):
    original = ctx.command
    try:
        ctx.command = replace(original, command_id=operation_id, params=params)
        handler(ctx)
    finally:
        ctx.command = original


def _caps(ctx, target):
    artifacts = [item for item in ctx.artifacts
                 if item.kind == "opening_caps" and item.payload.get("target") == target]
    if len(artifacts) != 1:
        raise ValueError("cap construction did not return one opening identity record")
    payload = artifacts[0].payload
    caps = payload.get("caps") or []
    count = payload.get("expected_count")
    if (payload.get("schema") != "foamcad.opening-caps.v1"
            or not payload.get("complete") or not isinstance(count, int)
            or count < 1 or len(caps) != count):
        raise ValueError("cap identities are incomplete; extraction rolled back")
    members = []
    for cap in caps:
        member = cap.get("member")
        signature = cap.get("signature") or {}
        if (cap.get("object") != target or not member
                or not signature.get("content_hash")):
            raise ValueError("cap identity lacks a stable geometric signature")
        members.append(member)
    if len(set(members)) != len(members):
        raise ValueError("cap identities contain duplicates")
    return members


def extract_prepared(ctx):
    """Execute the selected stages in one Facade lifecycle and undo unit."""
    params = ctx.command.params
    walls = params.get("walls")
    if not isinstance(walls, (list, tuple)) or not walls or not all(
            isinstance(wall, str) and wall for wall in walls):
        raise ValueError("CFD.EXTRACT_PREPARED requires nonempty walls=[object names]")
    if len(set(walls)) != len(walls):
        raise ValueError("CFD.EXTRACT_PREPARED walls contain duplicates")
    cap = params.get("cap_openings", False)
    name = params.get("name_caps", False)
    if not isinstance(cap, bool) or not isinstance(name, bool):
        raise ValueError("cap_openings and name_caps must be Boolean")
    if name and not cap:
        raise ValueError("name_caps requires cap_openings")

    openings = params.get("openings") or []
    if not isinstance(openings, (list, tuple)) or not all(
            isinstance(ref, str) and "." in ref for ref in openings):
        raise ValueError("openings must be a list of 'Object.FaceN' references")
    opened = {ref.partition(".")[0] for ref in openings}

    extraction_walls = list(walls)
    enclosures = []
    ordinal = 0
    if cap:
        extraction_walls = []
        for wall in walls:
            obj = ctx.document.getObject(wall)
            if obj is None or not hasattr(obj, "Shape"):
                raise GeometryError("CFD.EXTRACT_PREPARED: %s is not a shape in the document" % wall)
            shape = obj.Shape
            if not _free_edges(shape):
                # A closed solid duct: its openings are the picked end faces,
                # sealed by plugs at extraction (TI-E-003), not by caps here.
                if wall not in opened:
                    # BUG-2915: a refusal about the model, not a value the caller typed wrong.
                    raise GeometryError(
                        "CFD.EXTRACT_PREPARED: %s has no open boundary to cap; pick the end face around "
                        "each opening of the duct and apply again" % wall)
                extraction_walls.append(wall)
                continue
            surface_only = not shape.Solids
            # BUG-264 NEW-8: the cap stage takes the repair budget the call gives.
            cap_params = {"target": wall}
            for key in ("policy", "tolerance", "max_deviation"):
                if params.get(key) is not None:
                    cap_params[key] = params[key]
            _stage(ctx, "PREP.CAP_OPENING", cap_params, cap_opening)
            records = [item.payload for item in ctx.artifacts
                       if item.kind == "opening_caps"]
            capped = records[-1]["target"]
            members = _caps(ctx, capped)
            extraction_walls.append(capped)
            if surface_only and len(members) >= 2:
                # A surface duct capped at inlet and outlet: the capped skin
                # bounds the fluid itself. One cap still means a hollow body.
                enclosures.append(capped)
            if name:
                for member in members:
                    ordinal += 1
                    _stage(ctx, "SEM.SURFACE.CREATE", {
                        "name": "Opening Cap %s %d" % (capped, ordinal),
                        "role": "interface_side", "members": [member],
                    }, surface_create)
    extract_params = {"walls": extraction_walls}
    if enclosures:
        extract_params["enclosures"] = enclosures
    if openings:
        extract_params["openings"] = list(openings)
    # BUG-3155: the repair budget reaches the extraction stage too, not only the cap stage.
    for key in ("name", "region_name", "contact_tolerance", "leak_max_gap", "seed", "outside",
                "caps_accepted", "seeds", "port_names", "port_roles",
                "policy", "tolerance", "max_deviation"):
        if key in params:
            extract_params[key] = params[key]
    _stage(ctx, "CFD.EXTRACT_INTERNAL", extract_params, extract_internal)
    if openings and name:
        _name_plugged_openings(ctx, openings, ordinal)


def _name_plugged_openings(ctx, openings, ordinal):
    """Name the fluid faces that lie in the picked openings."""
    cap_faces = []
    for ref in openings:
        obj_name, _, sub = ref.partition(".")
        face = world_shape(ctx.document.getObject(obj_name)).getElement(sub)
        cap_faces.extend(opening_plug(face)[1])
    records = [item.payload for item in ctx.artifacts if item.kind == "extracted_cavities"]
    fluids = [cavity["object"] for cavity in records[-1]["cavities"]] if records else []
    if len(fluids) != 1:
        raise ValueError("opening naming needs exactly one extracted fluid volume")
    fluid = ctx.document.getObject(fluids[0])
    _opening_cap_artifact(ctx, fluid, cap_faces, tolerance_from_params(ctx.command.params))
    for member in _caps(ctx, fluid.Name):
        ordinal += 1
        _stage(ctx, "SEM.SURFACE.CREATE", {
            "name": "Opening Cap %s %d" % (fluid.Name, ordinal),
            "role": "interface_side", "members": [member],
        }, surface_create)
