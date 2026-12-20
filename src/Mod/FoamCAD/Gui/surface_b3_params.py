# SPDX-License-Identifier: LGPL-2.1-or-later
"""B3 (SF-3, SF-5, SF-6): what the new surface tools send to their facade ops -- pure.

Same contract as ``surface_params``: a pick is ``(object name, sub-element or "", point or None)`` in
pick order; a builder raises ValueError with a sentence the panel shows when the picks or the values
cannot make a valid request.
"""

from __future__ import annotations

try:
    from .surface_params import mm, refs
except ImportError:  # pragma: no cover - FoamCAD flat import path
    from surface_params import mm, refs  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

LEVELS = ("G0", "G1", "G2")
ALIGN = ("Auto", "Keep", "Reverse")
PROFILE_KINDS = ("Extrude", "Revolve", "Sweep")
EXTRUDE_DIRECTIONS = ("Normal", "X", "Y", "Z")
UNTRIM_MODES = ("All (natural surface)", "Holes (every inner loop)", "Loop (the picked edge)")
UNTRIM_KEYS = {UNTRIM_MODES[0]: "all", UNTRIM_MODES[1]: "holes", UNTRIM_MODES[2]: "loop"}
PATCH_MODES = ("Auto", "Boundary (tangent patch)", "Fill (plate)", "None (leave open)")
PATCH_KEYS = {PATCH_MODES[0]: "auto", PATCH_MODES[1]: "boundary", PATCH_MODES[2]: "fill", PATCH_MODES[3]: "none"}
ORIENT_ACTIONS = ("Flip", "Unify")
#: Most edges one Boundary panel takes (a loop of more than four is filled n-sided, BUG-930).
MAX_BOUNDARY_EDGES = 12


def _edges(picks, low, high, what):
    edges = refs(picks, ("Edge",))
    if not low <= len(edges) <= high:
        raise ValueError(what)
    return edges


def curve_edge_refs(refs, shape_of):
    """BUG-3875: picks for an edges-only list: a whole-object pick of a curve (a shape with edges and no faces:
    a line, a sketch, a wire) becomes its edges in order (``Obj.Edge1`` ...); every other ref is kept as it is.
    *shape_of(name)* is the object's shape or None."""
    out = []
    for ref in refs:
        ref = str(ref)
        shape = None if "." in ref else shape_of(ref)
        edges = list(getattr(shape, "Edges", None) or ()) if shape is not None else []
        if edges and not list(getattr(shape, "Faces", None) or ()):
            out.extend(f"{ref}.Edge{index}" for index in range(1, len(edges) + 1))
        else:
            out.append(ref)
    return out


def _supports(text):
    """'1=Body.Face2; 3=Body.Face5' -> {1: 'Body.Face2', 3: 'Body.Face5'}."""
    out = {}
    for chunk in [c for c in str(text).split(";") if c.strip()]:
        side, sep, ref = chunk.partition("=")
        try:
            number = int(side)
            if not sep or not ref.strip() or number < 1:
                raise ValueError
        except ValueError:
            raise ValueError(tr("Supports: 'side=Obj.FaceN' pairs separated by ';', e.g. 1=Body.Face2; "
                                "3=Body.Face5")) \
                from None
        out[number] = ref.strip()
    return out


def boundary(picks, values):
    """Edges in pick order (2, or a loop of 3 or more), each with its continuity; supports are found, or typed by side."""
    edges = _edges(picks, 2, MAX_BOUNDARY_EDGES, tr("pick at least two boundary edges, in order around the patch"))
    supports = _supports(values.get("supports", ""))
    scale = float(values.get("scale", 1.0))
    entries = []
    for index, ref in enumerate(edges, 1):
        level = values.get(f"c{index}", "G0")
        if level == "G0" and index not in supports:
            entries.append(ref)
            continue
        entry = {"edge": ref, "continuity": level, "scale": scale}
        if index in supports:
            entry["support"] = supports[index]
        entries.append(entry)
    unknown = [s for s in supports if s > len(edges)]
    if unknown:
        raise ValueError(tr("Supports names side %d but only %d edges are picked") % (unknown[0], len(edges)))
    payload = {"boundary": entries, "poles": int(values.get("poles", 12)), "tolerance": mm(values["tolerance"])}
    if "angle_tolerance" in values:
        payload["angle_tolerance"] = values["angle_tolerance"]
    # BUG-930: raise the pole count until the fit meets its tolerances; OD-10: sent either way, the op default is on
    payload["auto_poles"] = bool(values.get("auto_poles"))
    return payload


def ruled(picks, values):
    curves = refs(picks, ("Edge",))
    if len(curves) != 2:
        raise ValueError(tr("pick the two curves (edges or curve objects)"))
    return {"curves": curves, "align": str(values.get("align", "Auto")).lower()}


def planar(picks, values):
    boundary_refs = refs(picks, ("Edge",))
    if not boundary_refs:
        raise ValueError(tr("pick the closed boundary: its edges or its curve object"))
    return {"boundary": boundary_refs, "tolerance": mm(values["tolerance"])}


def profile(picks, values):
    """The first pick is the profile; Revolve takes an optional axis edge, Sweep a path."""
    curves = refs(picks, ("Edge",))
    if not curves:
        raise ValueError(tr("pick the profile curve first"))
    kind = str(values["kind"]).lower()
    payload = {"profile": curves[0], "kind": kind}
    if kind == "extrude":
        payload["length"] = mm(values["length"])
        payload["direction"] = str(values.get("direction", "Normal"))
        payload["direction"] = "normal" if payload["direction"] == "Normal" else payload["direction"]
        payload["symmetric"] = bool(values.get("symmetric", False))
    elif kind == "revolve":
        payload["axis"] = curves[1] if len(curves) > 1 else str(values.get("axis", "Z"))
        if "angle" in values:
            payload["angle"] = values["angle"]
        payload["symmetric"] = bool(values.get("symmetric", False))
    else:
        if len(curves) < 2:
            raise ValueError(tr("Sweep: pick the profile, then the path curve"))
        payload["path"] = curves[1]
        payload["frenet"] = bool(values.get("frenet", False))
    return payload


def untrim(picks, values):
    faces = refs(picks, ("Face",), objects=False) or refs(picks, ("Face",))
    if not faces:
        raise ValueError(tr("pick the face to untrim"))
    mode = UNTRIM_KEYS.get(values.get("mode", UNTRIM_MODES[0]), "all")
    payload = {"source": faces[0], "mode": mode}
    if mode == "all" and float(values.get("margin", 0.0) or 0.0) > 0.0:
        payload["margin"] = mm(values["margin"])  # BUG-932: reach of an unbounded natural surface
    if mode == "loop":
        edges = refs(picks, ("Edge",), objects=False)
        if not edges:
            raise ValueError(tr("Loop: also pick one edge of the hole to remove"))
        payload["loop"] = edges[0]
    return payload


def delete_face(picks, values):
    faces = refs(picks, ("Face",), objects=False)
    if not faces:
        raise ValueError(tr("pick the faces of the surface body to delete"))
    return {"delete": faces, "patch": PATCH_KEYS.get(values.get("patch", PATCH_MODES[0]), "auto"),
            "continuity": values.get("continuity", "G1"), "poles": int(values.get("poles", 12)),
            "tolerance": mm(values["tolerance"])}


def rebuild(picks, values):
    faces = refs(picks, ("Face",))
    if len(faces) != 1:
        raise ValueError(tr("pick the one face to rebuild"))
    payload = {"source": faces[0], "u_poles": int(values["u_poles"]), "v_poles": int(values["v_poles"]),
               "u_degree": int(values["u_degree"]), "v_degree": int(values["v_degree"])}
    tolerance = values.get("tolerance")
    if tolerance is not None and (tolerance.value if hasattr(tolerance, "value") else float(tolerance)) > 0:
        payload["tolerance"] = mm(tolerance)
    locks = {side: values["lock_" + side] for side in ("u0", "u1", "v0", "v1")
             if values.get("lock_" + side, "none") != "none"}
    if locks:  # BUG-932: those sides keep their continuity with the neighbours
        payload["locks"] = locks
    return payload


def to_nurbs(picks, values):
    source = refs(picks, ("Face",))
    if not source:
        raise ValueError(tr("pick the faces or surface bodies to convert"))
    return {"source": source}


def orient(picks, values):
    source = refs(picks, ("Face",))
    if not source:
        raise ValueError(tr("pick the faces or surface body to orient"))
    return {"source": source, "action": str(values.get("action", "Flip")).lower()}
