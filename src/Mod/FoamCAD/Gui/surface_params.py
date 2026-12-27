# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-46: what each Surface-tab command sends to its facade op -- pure.

The commands in ``commands_surface.py`` read the selection and the options
panel; these functions turn the two into the op's parameters, so every
payload is testable without FoamCAD. A pick is ``(object name, sub-element
name or "", picked point or None)`` in pick order. A builder raises
ValueError with a sentence the panel shows when the picks or values cannot
make a valid request.
"""

from __future__ import annotations

import math

from foamcad.cad.number_text import read_list
from foamcad.facade import Quantity
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr, trn
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr, trn  # type: ignore[no-redef]

AXES = ("X", "Y", "Z")
#: Projection / trim directions offered in the panels, as unit vectors.
DIRECTIONS = {"-Z": [0.0, 0.0, -1.0], "Z": [0.0, 0.0, 1.0], "-Y": [0.0, -1.0, 0.0],
              "Y": [0.0, 1.0, 0.0], "-X": [-1.0, 0.0, 0.0], "X": [1.0, 0.0, 0.0]}
CONTINUITY = ("G0", "G1", "G2")
MATCH_SIDES = ("u0", "u1", "v0", "v1")
SYMMETRY_PLANES = ("XY", "XZ", "YZ")
EDIT_ACTIONS = {"Move poles": "move_poles", "Insert knot": "insert_knot",
                "Remove knot": "remove_knot", "Raise degree": "raise_degree", "Set weights": "set_weights"}
#: The panel fields each Edit Curve action reads (the rest are hidden).
EDIT_FIELDS = {"move_poles": ("mode", "poles", "dx", "dy", "dz", "preserve_start", "preserve_end"),
               "insert_knot": ("parameter", "multiplicity"),
               "remove_knot": ("knot", "tolerance"),
               "raise_degree": ("degree",),
               "set_weights": ("poles", "weights")}


def _is(sub, kinds):
    return any(sub.startswith(k) and sub[len(k):].isdigit() for k in kinds)


def refs(picks, kinds=(), objects=True):
    """'Obj.SubN' for picks whose sub-element is one of `kinds`; a whole-object pick gives 'Obj'."""
    out = []
    for name, sub, _point in picks:
        ref = name if not sub else f"{name}.{sub}" if _is(sub, kinds) else None
        if ref is not None and (sub or objects) and ref not in out:
            out.append(ref)
    return out


def pick_kind(pick):
    """'Face', 'Edge', 'Vertex' or 'Body' (a whole-object pick) -- the kinds a pick field takes."""
    sub = pick[1]
    return next((k for k in ("Face", "Edge", "Vertex") if _is(sub, (k,))), "Body" if not sub else "")


def pick_ref(pick):
    return f"{pick[0]}.{pick[1]}" if pick[1] else pick[0]


def assign_roles(roles, picks):
    """PLAN-021 A4-03: share the picks out over a tool's labelled slots, in pick order.

    *roles* are ``(name, label, kinds, limit)``; limit 0 is any number. A pick goes to the current slot
    when that slot takes its kind and has room, else to the next one that does; slots are never revisited,
    so pick order still means what the tool's instructions say. A slot of any number keeps to one
    object: a pick on another object goes on to the next slot ("the first picked body (or its faces)").
    Returns ``{name: tuple of refs}``; a pick no slot takes is left out.
    """
    out = {role[0]: [] for role in roles}
    current = 0
    for pick in picks:
        kind, ref = pick_kind(pick), pick_ref(pick)
        for index in range(current, len(roles)):
            name, _label, kinds, limit = roles[index]
            held = out[name]
            if limit == 0 and held and held[0].partition(".")[0] != pick[0] and index + 1 < len(roles):
                continue  # another object: the next slot's
            if kind in kinds and (limit == 0 or len(held) < limit) and ref not in held:
                current = index
                held.append(ref)
                break
    return {name: tuple(refs_) for name, refs_ in out.items()}


def clicked_points(picks):
    """BUG-3896: ref -> the newest point where it was clicked. A re-selection the forms make themselves (after a
    preview, a re-target) reaches the selection observer with the point (0, 0, 0); it is not a click and does
    not replace one, so Trim's Keep picked piece no longer read [0, 0, 0]."""
    points = {}
    for pick in picks:
        point = pick[2]
        if point is not None and all(float(c) == 0.0 for c in point):
            point = None
        if point is not None or pick_ref(pick) not in points:
            points[pick_ref(pick)] = point
    return points


def role_picks(roles, values, picks=()):
    """The (object, sub, point) picks the payload builders read, rebuilt from the role fields in role order.

    A pick field's value is a ref or a tuple of refs; the point where the user clicked survives from the
    selection the tool opened on (*picks*) for a ref that is still there.
    """
    points = clicked_points(picks)
    out = []
    for name, _label, _kinds, _limit in roles:
        value = values.get(name) or ()
        for ref in ((value,) if isinstance(value, str) else tuple(value)):
            obj, _dot, sub = ref.partition(".")
            out.append((obj, sub, points.get(ref)))
    return out


def mm(value):
    if isinstance(value, Quantity):  # a units-combo field delivers a Quantity (BUG-481)
        from foamcad.cad.units import to_mm

        value = to_mm(value)
    return Quantity(round(float(value), 9), "mm")


def numbers(text, what):
    """'10, 20; 30' -> [10.0, 20.0, 30.0]."""
    try:
        return read_list(str(text))
    except ValueError:
        raise ValueError(tr("{what} must be numbers separated by commas, e.g. 10, 20, 30").format(what=what)) from None


def direction_of(value):
    """PLAN-021 A4-09: a direction field's unit vector (x, y, z), or an axis name ('Z', '-Z', '+Z') -> [x, y, z]."""
    if isinstance(value, (tuple, list)):
        if len(value) != 3:
            raise ValueError(tr("a direction is three numbers"))
        return [float(c) for c in value]
    return list(DIRECTIONS[str(value).lstrip("+")])


def point_of(value, what):
    """PLAN-021 A4-08: a point field's (x, y, z) in mm, or 'x, y, z' text -> three mm Quantities; '' -> None."""
    if isinstance(value, (tuple, list)):
        if len(value) != 3:
            raise ValueError(tr("{what} is x, y, z in mm").format(what=what))
        return [mm(float(c)) for c in value]
    if not str(value).strip():
        return None
    values = numbers(value, what)
    if len(values) != 3:
        raise ValueError(tr("{what} is x, y, z in mm").format(what=what))
    return [mm(v) for v in values]


class NotReady(ValueError):
    """BUG-4658: the tool still waits for its first input; the panel shows this as the next step, not as an error."""


def triples(text, what):
    """'0,0,0; 10,0,5' -> [[0,0,0], [10,0,5]] in mm Quantities."""
    out = []
    for chunk in (c for c in str(text).split(";") if c.strip()):
        values = numbers(chunk, what)
        if len(values) != 3:
            raise ValueError(tr("{what}: each point is x, y, z; separate points with ';'").format(what=what))
        out.append([mm(v) for v in values])
    return out


def weights_text(text, count=None):
    """'1, 1, 2, 1' -> [1.0, 1.0, 2.0, 1.0]; every weight above zero, and *count* of them when known."""
    values = numbers(text, tr("Weights"))
    if any(w <= 0.0 for w in values):
        raise ValueError(tr("every weight must be above zero"))
    if count is not None and len(values) not in (0, 1, count):
        raise ValueError(tr("%d weights typed for %d poles") % (len(values), count))
    return values


def grid_poles(text, nu, nv):
    """1-based (i, j) pairs from 'i,j; ...' plus 'row N' (all poles of v row N) and 'col N' (u column N)."""
    out = []
    for chunk in [c.strip() for c in str(text).split(";") if c.strip()]:
        word, _, rest = chunk.partition(" ")
        if word.lower() in ("row", "col", "column") and rest.strip().isdigit():
            n = int(rest)
            if word.lower() == "row":
                if not 1 <= n <= nv:
                    raise ValueError(tr("row %d: the patch has %d rows") % (n, nv))
                out.extend([i, n] for i in range(1, nu + 1))
            else:
                if not 1 <= n <= nu:
                    raise ValueError(tr("column %d: the patch has %d columns") % (n, nu))
                out.extend([n, j] for j in range(1, nv + 1))
            continue
        try:
            pair = [int(p) for p in chunk.split(",")]
        except ValueError:
            pair = None
        if not pair or len(pair) != 2 or min(pair) < 1:
            raise ValueError(tr("Poles lists 1-based i,j pairs, or 'row N' / 'col N', separated by ';'"))
        out.append(pair)
    return out


def nearest_ends(a_ends, b_ends):
    """('start'|'end', 'start'|'end'): the closest pair of ends of two curves."""
    pairs = [(math.dist(pa, pb), ea, eb) for ea, pa in zip(("start", "end"), a_ends)
             for eb, pb in zip(("start", "end"), b_ends)]
    _d, ea, eb = min(pairs)
    return ea, eb


def default_stations(low, high, count=5):
    """`count` evenly spaced stations strictly inside [low, high], tidily rounded."""
    step = (high - low) / (count + 1)
    digits = max(0, 2 - int(math.floor(math.log10(abs(step))))) if step else 0
    return [round(low + step * (i + 1), digits) for i in range(count)]


# ------------------------------------------------------------------- curves


#: How the Spline panel reads its typed points.
SPLINE_POINTS = ("Through points", "Poles")


def spline(kind, picks, values):
    """CAD.CURVE.CREATE spline/polyline through picked vertices, else typed points.

    A spline with one picked edge and no vertices is fitted to that edge with
    the Fit poles count (Gate P1); the fit is closed exactly when the edge is.
    """
    payload = {"kind": kind, "closed": bool(values["closed"])}
    vertices = refs(picks, ("Vertex",), objects=False)
    edges = refs(picks, ("Edge",), objects=False)
    if kind == "spline" and len(vertices) < 2 and len(edges) == 1:
        payload = {"kind": kind, "fit": edges[0], "pole_count": int(values["pole_count"])}
        tolerance = mm(values.get("tolerance") or 0.0)
        if tolerance.value > 0.0:
            payload["tolerance"] = tolerance
        return payload
    if len(vertices) >= 2:
        payload["vertices"] = vertices
    elif str(values.get("points", "")).strip():
        if values.get("points_are") == SPLINE_POINTS[1]:
            payload["poles"] = triples(values["points"], tr("Poles"))
            payload["degree"] = int(values.get("degree", 3))
            payload.update(_spline_advanced(values, len(payload["poles"])))
        else:
            payload["points"] = triples(values["points"], tr("Points"))
            if len(payload["points"]) < 2:
                raise NotReady(tr("click the next point"))
    else:
        raise NotReady(tr("click points in the view, pick two or more vertices, or type points as "
                          "x, y, z; x, y, z{value}").format(
                             value=tr("; or pick one edge to fit") if kind == "spline" else ""))
    if kind == "spline":
        payload.update(_spline_tangents(values))
    return payload


def _spline_tangents(values):
    """start / end tangent typed as x, y, z (BUG-2499); empty fields are not sent."""
    out = {}
    for key, label in (("start_tangent", tr("Start tangent")), ("end_tangent", tr("End tangent"))):
        text = str(values.get(key, "")).strip()
        if text:
            vector = numbers(text, label)
            if len(vector) != 3:
                raise ValueError(tr("{what} is a direction x, y, z").format(what=label))
            out[key] = vector
    return out


def _spline_advanced(values, count):
    """weights / knots / mults typed under Advanced (D5, R2-B1); empty fields are not sent."""
    out = {}
    weights = weights_text(values.get("weights", ""), count)
    if weights:
        out["weights"] = weights * count if len(weights) == 1 else weights
    knots, mults = str(values.get("knots", "")).strip(), str(values.get("mults", "")).strip()
    if knots or mults:
        out["knots"] = numbers(knots, tr("Knots"))
        out["mults"] = [int(m) for m in numbers(mults, tr("Multiplicities"))]
    return out


def helix(values):
    axis = values["axis"]  # an axis name, or a direction field's vector (A4-09)
    return {"kind": "helix", "radius": values["radius"], "pitch": values["pitch"],
            "height": values["height"], "angle": values["angle"],
            "axis": direction_of(axis) if isinstance(axis, (tuple, list)) else axis,
            "position": [values["x"], values["y"], values["z"]],
            "left_handed": bool(values["left_handed"])}


def iso(picks, values):
    faces = refs(picks, ("Face",), objects=False)
    if len(faces) != 1:
        raise NotReady(tr("pick one face to take the iso curve on"))
    return {"kind": "iso", "face": faces[0], "direction": values["direction"].lower(),
            "parameter": float(values["parameter"])}


def refuse_extra_sketches(picks, type_of):
    """BUG-3966: a second sketch picked after the curve landed under Onto, where it has no face, and was dropped
    in silence (one ProjectedCurve, no message). Direction and Normal modes project one curve: a later sketch is
    named and refused. `type_of(name)` is the object's TypeId."""
    extra = [name for name, _sub, _ in picks[1:] if "Sketch" in str(type_of(name) or "")]
    if extra:
        raise ValueError(tr("Project Curve projects one curve per run; {names} is a sketch, not a face to project "
                            "onto. Project it in a second run").format(names=", ".join(dict.fromkeys(extra))))


def project(picks, values):
    """The first pick is the curve; every later pick is a target face or body."""
    if len(picks) < 2:
        raise ValueError(tr("pick the curve first, then the faces or bodies to project onto"))
    name, sub, _ = picks[0]
    source = f"{name}.{sub}" if sub else name
    targets = [r for r in refs(picks[1:], ("Face",)) if r.partition(".")[0] != name]
    if not targets:
        raise ValueError(tr("pick at least one target face or body besides the curve"))
    payload = {"source": source, "targets": targets, "mode": values["mode"].lower()}
    if payload["mode"] == "direction":
        payload["direction"] = direction_of(values["direction"])
    return payload


def intersect(picks):
    found = refs(picks, ("Face",))
    if len(found) != 2:
        raise ValueError(tr("pick two faces or two bodies to intersect"))
    return {"kind": "pair", "a": found[0], "b": found[1]}


def stations(target, values):
    cuts = numbers(values["stations"], tr("Stations"))
    if not cuts:
        raise ValueError(tr("type one or more stations, e.g. 100, 200, 300"))
    return {"kind": "stations", "target": target, "axis": values["axis"],
            "stations": [mm(s) for s in cuts]}


def blend_curve(picks, values):
    edges = refs(picks, ("Edge",))
    if len(edges) != 2:
        raise ValueError(tr("pick the two edges to bridge"))
    return {"start": edges[0], "start_end": values["start_end"], "end": edges[1],
            "end_end": values["end_end"],
            "continuity": [values["start_continuity"], values["end_continuity"]],
            "tension": [float(values["start_tension"]), float(values["end_tension"])]}


# ----------------------------------------------------------------- surfaces


# SM-41: the armed tools build their requests from ordered pick lists. `rows`
# is {list key: [{"ref": "Obj" | "Obj.SubN", per-row options...}, ...]}.


def _list(rows, key):
    return [row["ref"] for row in rows.get(key, ())]


def network_mode(rows):
    return "Boundary fill" if not rows.get("guides") else "Profiles + guides"


#: The boundary-fill types of CAD.SURFACE.NETWORK (BUG-2777: Constrained reaches max_degree, max_segments and the
#: two tolerances, under Advanced).
NETWORK_FILL_TYPES = ("Stretch", "Coons", "Curved", "Constrained")

#: The Network fields each mode reads.
NETWORK_FIELDS = {"Boundary fill": ("fill_type",), "Profiles + guides": ("samples", "tolerance", "guide_weight")}


def guide_tangents(rows, values, guides):
    """BUG-1050: the faces picked for the first / last guide -> CAD.LOFT / CAD.SURFACE.NETWORK guide_tangents."""
    tangents = [{"guide": guide, "face": faces[0], "weight": float(values.get("guide_weight", 1.0))}
                for guide, faces in ((guides[0], _list(rows, "guide_first_face")),
                                     (guides[-1], _list(rows, "guide_last_face"))) if faces]
    if tangents and len(guides) < 2:
        raise ValueError(tr("a guide tangent needs at least two guides"))
    return tangents


def network(rows, values):
    curves, guides = _list(rows, "curves"), _list(rows, "guides")
    if not guides:
        if _list(rows, "guide_first_face") or _list(rows, "guide_last_face"):
            raise ValueError(tr("a face tangent to a guide needs guides; pick the guides or remove the face"))
        if not 2 <= len(curves) <= 4:
            raise ValueError(tr("a boundary fill takes 2 to 4 edges; %d picked (pick guides too for "
                             "a surface through profiles and guides)") % len(curves))
        return {"boundaries": curves, "fill_type": values["fill_type"].lower()}
    if len(curves) < 2:
        raise ValueError(tr("a surface through guides needs two or more profiles; %d picked") % len(curves))
    payload = {"profiles": curves, "guides": guides, "samples": int(values["samples"]),
               "tolerance": values["tolerance"]}
    tangents = guide_tangents(rows, values, guides)
    if tangents:
        payload["guide_tangents"] = tangents
    return payload


def _support(row, none):
    support = row.get("support", none)
    return None if support == none else support


#: BUG-2459: the blend sides in words; "first" / "second" stay row keys.
_SIDE_WORDS = {"first": "first", "second": "second"}


def blend_surface(rows, values):
    payload = {}
    for side in ("first", "second"):
        picked = rows.get(side) or ()
        if not picked:
            raise ValueError(tr("pick one edge on each of the two faces to blend between (%s edge "
                             "missing)") % tr(_SIDE_WORDS.get(side, side)))
        payload[side + "_edge"] = picked[0]["ref"]
        face = _support(picked[0], "auto")
        if face is not None:
            payload[side + "_face"] = face
    payload.update(continuity=values["continuity"], first_tension=float(values["first_tension"]),
                   second_tension=float(values["second_tension"]),
                   reverse={"Auto": "auto", "Yes": True, "No": False}[values["reverse"]])
    payload.update(blend_extras(rows, values, payload))
    return payload


#: B4 (SF-7): the Blend panel's shape options. The labels are the panel's; the facade's keys follow.
BLEND_SECTIONS = {"Cubic": "cubic", "Conic": "conic"}
BLEND_MODES = {"Hermite": "hermite", "Rolling ball": "rolling_ball"}
BLEND_BALL_SIDES = {"Normal": "normal", "Reverse": "reverse"}


def blend_g1_only(values):
    """Conic sections and the rolling ball are G1: the panel pins Continuity to G1."""
    return values.get("section", "Cubic") == "Conic" or values.get("mode", "Hermite") == "Rolling ball"


def blend_extras(rows, values, payload):
    """Only what differs from the defaults is sent, so a plain blend keeps its old request."""
    out = {}
    rolling = values.get("mode", "Hermite") == "Rolling ball"
    if blend_g1_only(values):
        out["continuity"] = "G1"
    if rolling:
        out["mode"] = "rolling_ball"
        radius = values.get("radius")
        if radius is None or float(getattr(radius, "value", radius)) <= 0:
            raise ValueError(tr("Rolling ball needs a positive Radius"))
        out["radius"] = radius
        if values.get("ball_side", "Normal") != "Normal":
            out["ball_side"] = BLEND_BALL_SIDES[values["ball_side"]]
    else:
        if values.get("section", "Cubic") == "Conic":
            out["section"] = "conic"
            out["rho"] = float(values.get("rho", 0.5))
            rho_end = float(values.get("rho_end", 0.0))
            if rho_end > 0:
                out["rho_end"] = rho_end
        for side in ("first", "second"):
            held = rows.get(side + "_hold") or ()
            if held:
                out[side + "_hold"] = held[0]["ref"]
        if values.get("trim_support") and any(rows.get(side + "_hold") for side in ("first", "second")):
            out["trim_support"] = True  # BUG-940: cut the held support back to its hold line
    for side in ("first", "second"):
        end = float(values.get(side + "_tension_end", 0.0))
        if end > 0:  # 0: the same tension all the way along
            out[side + "_tension_end"] = end
    return out


LOFT_CONDITIONS = ("G0", "Normal", "Tangent")
#: B2: how a thin wall sits on its section, and how a sweep profile is placed on the path.
THIN_SIDES = ("Both", "Inside", "Outside", "Left", "Right")
ORIENTATIONS = ("As drawn", "Normal to path")
#: What a section row can be besides a plain interpolated section (Loft interior condition).
INTERIOR_CHOICES = ("Free", "Normal")
#: Fields every solid-making mode shares (thin wall, merge faces); thin_wall / thin_side follow `thin`.
POST_FIELDS = ("thin", "merge_faces")
#: The Loft fields each mode reads.
LOFT_FIELDS = {"plain": ("solid", "ruled", "closed", "max_degree", "normalize", "tolerance", "start", "end")
               + POST_FIELDS,
               "conditioned": ("solid", "start", "end", "start_weight", "end_weight", "fit_tolerance",
                               "interior_weight") + POST_FIELDS,
               "centerline": ("solid", "scale", "twist", "twist_turns") + POST_FIELDS,
               "guided": ("samples", "fit_tolerance", "guide_weight")}


def interior_rows(rows):
    """0-based indices of the section rows set to an interior Normal condition."""
    return [i for i, row in enumerate(rows.get("sections") or ()) if row.get("interior", "Free") == "Normal"]


def loft_mode(rows, values):
    if rows.get("guides"):
        return "guided"
    if rows.get("centerline"):
        return "centerline"
    if (values["start"] != "G0" or values["end"] != "G0" or rows.get("seams")
            or interior_rows(rows)):
        return "conditioned"
    return "plain"


def post_shown(values):
    """thin_wall / thin_side show with Thin wall."""
    return {"thin_wall", "thin_side"} if values.get("thin") else set()


def loft_shown(rows, values):
    """The Loft fields on show: the mode's, less a weight whose end is G0."""
    mode = loft_mode(rows, values)
    shown = set(LOFT_FIELDS[mode])
    if mode != "guided":
        shown |= post_shown(values)
    for end in ("start", "end"):
        if values[end] == "G0":
            shown.discard(end + "_weight")
    if not interior_rows(rows):
        shown.discard("interior_weight")
    if mode == "centerline":  # BUG-926: a law (or a guide) on a centreline loft has a fit tolerance
        guided = bool(rows.get("guide"))
        if loft_laws(values) or guided:
            shown.add("fit_tolerance")
        if guided:
            shown.discard("scale")  # the guide sets the scale
    return shown


def loft_laws(values):
    """Whether the Loft panel's scale / twist laws are set (a centreline loft, BUG-926)."""
    return (float(values.get("scale", 1.0)) != 1.0 or float(values.get("twist", 0.0) or 0.0) != 0.0
            or float(values.get("twist_turns", 0.0) or 0.0) != 0.0)


def _owner(ref):
    return ref.partition(".")[0]


def post_payload(rows, values, what):
    """The thin / merge_faces / cut keys shared by Loft and Sweep (B2)."""
    payload = {}
    if values.get("thin"):
        thickness = values.get("thin_wall")
        if thickness is None:
            raise ValueError(tr("%s: type the wall thickness for Thin wall") % what)
        payload["thin"] = thickness
        side = values.get("thin_side", "Both")
        if side != "Both":
            payload["thin_side"] = side.lower()
    if values.get("merge_faces"):
        payload["merge_faces"] = True
    cut = _list(rows, "cut_from")
    if cut:
        payload["cut"] = _owner(cut[0])
    return payload


def _seams(rows, sections):
    """One seam vertex per section, in section order ('A.Vertex2'); every section needs one."""
    seams = _list(rows, "seams")
    if not seams:
        return None
    by_owner = {}
    for ref in seams:
        if _owner(ref) in by_owner:
            raise ValueError(tr("pick one seam vertex per section; %s has two") % _owner(ref))
        by_owner[_owner(ref)] = ref
    stray = [o for o in by_owner if o not in sections]
    if stray:
        raise ValueError(tr("the seam vertex on %s is not on one of the sections") % ", ".join(stray))
    missing = [name for name in sections if name not in by_owner]
    if missing:
        raise ValueError(tr("pick a seam vertex on every section (missing: %s)") % ", ".join(missing))
    return [by_owner[name] for name in sections]


#: BUG-2459: a loft end in words (the message) and its field label; "start" / "end" stay keys.
_END_WORD = {"start": "start", "end": "end"}
_END_FIELD = {"start": "Start", "end": "End"}


def _condition(rows, values, end):
    kind = values[end]
    faces = _list(rows, end + "_face")
    word = tr(_END_WORD.get(end, end))
    if kind == "Tangent" and not faces:
        raise ValueError(tr("pick the face the loft leaves tangent to at its %s") % word)
    if kind != "Tangent" and faces:
        raise ValueError(tr("the %s face applies to a tangent %s; set %s to Tangent or remove the face")
                         % (word, word, tr(_END_FIELD.get(end, end))))
    if kind == "G0":
        return "g0"
    spec = {"condition": kind.lower(), "weight": float(values[end + "_weight"])}
    if faces:
        spec["face"] = faces[0]
    return spec


def loft(rows, values):
    """CAD.LOFT: plain (Part::Loft), start/end conditions, or through guides."""
    sections = _list(rows, "sections")
    if len(sections) < 2:
        raise ValueError(tr("pick two or more sections, in order; %d picked") % len(sections))
    mode = loft_mode(rows, values)
    if mode != "guided" and (_list(rows, "guide_first_face") or _list(rows, "guide_last_face")):
        raise ValueError(tr("a face tangent to a guide needs guides; pick the guides or remove the face"))
    if mode == "guided":
        if _list(rows, "start_face") or _list(rows, "end_face"):
            raise ValueError(tr("start and end faces do not apply with guides; remove them or the guides"))
        extras = [name for name in ("centerline", "seams", "cut_from") if rows.get(name)]
        if extras or interior_rows(rows) or values.get("thin") or values.get("merge_faces"):
            raise ValueError(tr("guides build a surface; remove the centreline, seams, interior sections, "
                             "cut body, thin wall and merge faces, or the guides"))
        guides = _list(rows, "guides")
        payload = {"sections": sections, "guides": guides, "solid": False,
                   "samples": int(values["samples"]), "tolerance": values["fit_tolerance"]}
        tangents = guide_tangents(rows, values, guides)
        if tangents:
            payload["guide_tangents"] = tangents
        return payload
    if mode == "centerline":
        if rows.get("seams") or interior_rows(rows) or values["start"] != "G0" or values["end"] != "G0":
            raise ValueError(tr("a centreline sweeps the sections along the curve; remove the seams, "
                             "interior sections and start / end conditions, or the centreline"))
        payload = {"sections": sections, "centerline": _owner(_list(rows, "centerline")[0]),
                   "solid": bool(values["solid"])}
        guide = _list(rows, "guide")
        if guide and float(values.get("scale", 1.0)) != 1.0:
            raise ValueError(tr("the guide sets the scale; set End scale to 1 or remove the guide"))
        if loft_laws(values) or guide:
            if float(values.get("scale", 1.0)) != 1.0:
                payload["scale"] = float(values["scale"])
            if float(values.get("twist", 0.0) or 0.0) != 0.0:
                payload["twist"] = Quantity(float(values["twist"]), "deg")
            if float(values.get("twist_turns", 0.0) or 0.0) != 0.0:
                payload["twist_turns"] = float(values["twist_turns"])
            if guide:
                payload["guide"] = guide[0]
            payload["tolerance"] = values["fit_tolerance"]
        payload.update(post_payload(rows, values, tr("Loft")))
        return payload
    if mode == "conditioned":
        payload = {"sections": sections, "solid": bool(values["solid"]),
                   "start": _condition(rows, values, "start"), "end": _condition(rows, values, "end"),
                   "tolerance": values["fit_tolerance"]}
        inner = interior_rows(rows)
        if inner:
            ends = [i + 1 for i in inner if i in (0, len(sections) - 1)]
            if ends:
                raise ValueError(tr("section %s is an end section; shape the ends with Start / End, not "
                                 "an interior condition") % ends[0])
            payload["interior"] = [{"section": i + 1, "weight": float(values.get("interior_weight", 1.0))}
                                   for i in inner]
        seams = _seams(rows, sections)
        if seams:
            payload["seams"] = seams
        # E4 (BUG-924): a thin wall takes the conditions too (each offset loop is lofted with them)
        payload.update(post_payload(rows, values, tr("Loft")))
        return payload
    for end in ("start", "end"):
        _condition(rows, values, end)  # a face picked with a G0 end
    payload = {"sections": sections, "solid": bool(values["solid"]), "ruled": bool(values["ruled"]),
               "closed": bool(values["closed"]), "max_degree": int(values["max_degree"])}
    if values["normalize"]:
        # A length field is already a Quantity in the unit the user picked.
        payload["normalize"] = {"tolerance": values["tolerance"]}
    payload.update(post_payload(rows, values, tr("Loft")))
    return payload


SWEEP_MODES = ("Corrected", "Frenet", "Fixed", "Binormal", "Auxiliary")


def sweep_laws(values):
    return (float(values["scale"]) != 1.0 or float(values["twist"]) != 0.0
            or float(values.get("twist_turns", 0.0) or 0.0) != 0.0
            or bool(str(values.get("scale_law", "") or "").strip()))


def scale_law(text):
    """The Sweep panel's Scale law text -> CAD.SWEEP scale rows; '' -> None (BUG-2472).

    Rows 's: k' (one scale), or 's: kx, ky' (a law per profile axis: kx along the profile's X, ky along
    its Y), separated by ';'. '0: 1, 1; 0.5: 0.5, 1.5; 1: 1, 1' -> [[0, 1, 1], [0.5, 0.5, 1.5], [1, 1, 1]].
    The operation checks the rest (s from 0 to 1 increasing, every row the same width, scales above 0)."""
    rows = []
    for chunk in (c.strip() for c in str(text or "").split(";") if c.strip()):
        at, colon, rest = chunk.partition(":")
        values = numbers(rest, tr("Scale law")) if colon else []
        if not colon or len(numbers(at, tr("Scale law"))) != 1 or len(values) not in (1, 2):
            raise ValueError(tr("Scale law: each row is s: k or s: kx, ky; separate the rows with ';'"))
        rows.append(numbers(at, tr("Scale law")) + values)
    return rows or None


def helix_pitch(values):
    """The Helix pitch field as a Quantity, or None when the sweep follows a picked path."""
    pitch = values.get("helix_pitch")
    return pitch if float(getattr(pitch, "value", pitch) or 0.0) > 0.0 else None


def sweep_shown(values, rows=None):
    shown = {"solid", "mode", "scale", "scale_law", "twist", "twist_turns", "helix_pitch", "orientation", "thin",
             "merge_faces"} | post_shown(values)
    if helix_pitch(values) is not None:
        shown |= {"helix_turns", "helix_axis", "helix_left"}
    if values["mode"] == "Binormal":
        shown.add("binormal")
    guided = bool((rows or {}).get("guide"))
    shown.add("tolerance" if sweep_laws(values) or guided else "transition")
    if guided:
        shown -= {"scale", "scale_law"}  # the guide sets the scale
    return shown


def sweep_slots_shown(values):
    """BUG-3607: the Sweep pick lists that apply: the Auxiliary spine only in Auxiliary orientation, the Helix axis
    edge only for a helix sweep (Helix pitch above 0). A list holding picks is shown whatever this says."""
    hidden = set()
    if values.get("mode") != "Auxiliary":
        hidden.add("auxiliary")
    if helix_pitch(values) is None:
        hidden.add("helix_axis_edge")
    return {"profiles", "path", "auxiliary", "guide", "cut_from", "helix_axis_edge"} - hidden


def sweep(rows, values):
    """CAD.SWEEP: profiles along a path object or a chain of its edges."""
    profiles, path = _list(rows, "profiles"), _list(rows, "path")
    if not profiles:
        raise ValueError(tr("pick the profile (or several sections, in order)"))
    pitch = helix_pitch(values)
    if pitch is not None and path:
        raise ValueError(tr("a helix sweep makes its own path; remove the picked path or set Helix pitch to 0"))
    if pitch is None and _list(rows, "helix_axis_edge"):
        raise ValueError(tr("the helix axis edge applies to a helix sweep; set Helix pitch or remove the edge"))
    if not path and pitch is None:
        raise ValueError(tr("pick the path: one object, or the edges of one object (or set Helix pitch)"))
    payload = {"profile": profiles[0]} if len(profiles) == 1 else {"sections": profiles}
    if pitch is not None:
        axis_edge = _list(rows, "helix_axis_edge")
        payload.update(helix_pitch=pitch, helix_turns=float(values.get("helix_turns", 1.0)),
                       helix_axis=axis_edge[0] if axis_edge else values.get("helix_axis", "Z"),
                       helix_left=bool(values.get("helix_left")))
    else:
        owners = {ref.partition(".")[0] for ref in path}
        if len(owners) != 1:
            raise ValueError(tr("the path edges must all be on one object; picked on %s") % ", ".join(sorted(owners)))
        payload["path"] = owners.pop()
        subs = [ref.partition(".")[2] for ref in path]
        if any(subs):
            if not all(_is(sub, ("Edge",)) for sub in subs):
                raise ValueError(tr("pick the whole path object, or only its edges"))
            payload["path_edges"] = [int(sub[4:]) for sub in subs]
    payload["solid"] = bool(values["solid"])
    mode = values["mode"]
    payload["mode"] = mode.lower()
    if mode == "Binormal":
        payload["binormal"] = DIRECTIONS[values["binormal"]]
    auxiliary = _list(rows, "auxiliary")
    if mode == "Auxiliary":
        if not auxiliary:
            raise ValueError(tr("pick the auxiliary spine the profile's orientation follows"))
        payload["auxiliary"] = auxiliary[0]
    elif auxiliary:
        raise ValueError(tr("the auxiliary spine applies to Auxiliary mode; set Mode or remove it"))
    guide = _list(rows, "guide")
    if guide:
        if len(profiles) != 1:
            raise ValueError(tr("a guide curve applies to one profile; %d picked") % len(profiles))
        if float(values["scale"]) != 1.0 or scale_law(values.get("scale_law")) is not None:
            raise ValueError(tr("the guide sets the profile's scale; set End scale to 1, clear the Scale law or "
                             "remove the guide"))
        if len(guide) == 2:  # E4: two guides set the profile's size, position and turn
            if float(values.get("twist", 0.0) or 0.0) != 0.0 or float(values.get("twist_turns", 0.0) or 0.0) != 0.0:
                raise ValueError(tr("two guides set the profile's turn; set Twist to 0 or pick one guide"))
            if mode != "Corrected":
                raise ValueError(tr("two guides set the profile's frame; set Orientation to Corrected"))
        payload["guide"] = list(guide) if len(guide) == 2 else guide[0]
    if sweep_laws(values) or guide:
        law = scale_law(values.get("scale_law"))
        if law is not None:
            if float(values["scale"]) != 1.0:
                raise ValueError(tr("give an End scale or a Scale law, not both; set End scale to 1"))
            payload["scale"] = law
        elif float(values["scale"]) != 1.0:
            payload["scale"] = float(values["scale"])
        if float(values["twist"]) != 0.0:
            payload["twist"] = Quantity(float(values["twist"]), "deg")
        if float(values.get("twist_turns", 0.0) or 0.0) != 0.0:
            payload["twist_turns"] = float(values["twist_turns"])
        payload["tolerance"] = values["tolerance"]
    else:
        payload["transition"] = values["transition"]
    if values.get("orientation", "As drawn") != "As drawn":
        payload["profile_orientation"] = values["orientation"].lower().replace(" ", "_")
    payload.update(post_payload(rows, values, tr("Sweep")))
    return payload


#: Surface::Filling's settings on the Fill panel, in field order (all in the Advanced group).
FILL_SETTINGS = ("degree", "points_on_curve", "iterations", "max_degree", "max_segments", "anisotropy",
                 "tolerance_3d", "tolerance_g1", "tolerance_g2", "tolerance_2d")


def fill_mode(rows):
    """'legacy' (one wire or open body, every open loop) or 'filling' (edges, guides, points)."""
    boundaries = rows.get("boundaries") or ()
    if (len(boundaries) == 1 and "." not in boundaries[0]["ref"]
            and not rows.get("guides") and not rows.get("points")):
        return "legacy"
    return "filling"


#: The Coons patch (method="constrained", BUG-1064) reads these settings and nothing else of FILL_SETTINGS.
PATCH_FIELDS = ("max_degree", "max_segments", "tolerance_3d", "tolerance_g1")


def fill_shown(rows, values=None):
    """Wire for a whole-object boundary; the Surface::Filling settings for a constrained fill."""
    shown = set(FILL_SETTINGS) if fill_mode(rows) == "filling" else set()
    if values is not None and shown:  # the panel passes its values; the Coons patch toggle belongs to edge fills
        shown = {"constrained", "swap_uv", *PATCH_FIELDS} if values.get("constrained") else shown | {"constrained"}
    if any("." not in row["ref"] for row in rows.get("boundaries") or ()):
        shown.add("wire")
    return shown


def _constraint(row, what):
    continuity, support = row.get("continuity", "G0"), _support(row, "none")
    if continuity != "G0" and support is None:
        raise ValueError(tr("%s %s is %s and needs a support face; pick one in its row")
                         % (what, row["ref"], continuity))
    if continuity == "G0" and support is None:
        return row["ref"]
    spec = {"edge": row["ref"], "continuity": continuity}
    if support is not None:
        spec["support"] = support
    return spec


def fill(rows, values, edges_of=None):
    """CAD.SURFACE.FILL: the legacy fill of one object, or a constrained Surface::Filling.

    M7 D-B040-2: several whole curve objects picked (in the tree) are taken as their edges, as the sibling
    surface tools take them; ``edges_of(name)`` gives an object's edge count."""
    boundaries = rows.get("boundaries") or ()
    if edges_of is not None and len(boundaries) > 1 and any("." not in row["ref"] for row in boundaries):
        rows = dict(rows, boundaries=[dict(row, ref=ref) for row in boundaries for ref in (
            [row["ref"]] if "." in row["ref"] else
            ["%s.Edge%d" % (row["ref"], i) for i in range(1, int(edges_of(row["ref"]) or 0) + 1)])])
        boundaries = rows["boundaries"]
    if not boundaries:
        raise ValueError(tr("pick the boundary edges in order around the hole, or one wire or open body"))
    if fill_mode(rows) == "legacy":
        payload = {"boundary": boundaries[0]["ref"]}
        if int(values["wire"]):
            payload["wire"] = int(values["wire"])
        return payload
    if values.get("constrained"):
        return fill_patch(rows, values)
    payload = {"method": "filling"}
    whole = [row["ref"] for row in boundaries if "." not in row["ref"]]
    if whole:
        if len(boundaries) != 1:
            raise ValueError(tr("pick boundary edges (or whole curves), or one wire object, not both"))
        payload.update(boundary=whole[0], wire=int(values["wire"]))
    else:
        payload["boundaries"] = [_constraint(row, tr("boundary")) for row in boundaries]
    if rows.get("guides"):
        payload["guides"] = [_constraint(row, tr("guide")) for row in rows["guides"]]
    if rows.get("points"):
        payload["points"] = _list(rows, "points")
    for key in FILL_SETTINGS:
        value = values[key]
        if key == "anisotropy":
            value = bool(value)
        elif key == "tolerance_g1":
            value = Quantity(float(value), "deg")
        elif key in ("tolerance_g2", "tolerance_2d"):
            value = float(value)
        elif key != "tolerance_3d":
            value = int(value)
        payload[key] = value
    return payload


def fill_patch(rows, values):
    """CAD.SURFACE.FILL method="constrained": 3-4 edges, a G0/G1 condition each; the first and third face each other."""
    boundaries = rows.get("boundaries") or ()
    if any("." not in row["ref"] for row in boundaries):
        raise ValueError(tr("a Coons patch takes 3 or 4 picked edges, not a wire object"))
    if not 3 <= len(boundaries) <= 4:
        raise ValueError(tr(
                "a Coons patch fills 3 or 4 edges; %d picked (use the plate fill for more)") % len(boundaries))
    if rows.get("guides") or rows.get("points"):
        raise ValueError(tr("a Coons patch takes no guides or points; clear Coons patch or remove them"))
    for row in boundaries:
        if row.get("continuity", "G0") == "G2":
            raise ValueError(tr("%s is G2; a Coons patch holds G0 or G1 per edge") % row["ref"])
    items = [_constraint(row, tr("boundary")) for row in boundaries]
    if values.get("swap_uv"):
        items = items[1:] + items[:1]  # the second edge becomes the first: U and V trade places
    return {"method": "constrained", "boundaries": items,
            "max_degree": int(values["max_degree"]), "max_segments": int(values["max_segments"]),
            "tolerance_3d": values["tolerance_3d"],
            "tolerance_g1": Quantity(float(values["tolerance_g1"]), "deg")}


EXTEND_MODES = ("Natural", "Tangent", "Curvature", "Auto")
EXTEND_UNTIL = ("Length", "Picked face", "Point")


def extend(picks, values):
    """Extend one picked edge by Length, up to a picked face, or to a typed point; or every edge of a face."""
    mode = str(values.get("mode", "Natural")).lower()
    faces = refs(picks, ("Face",), objects=False)
    if values.get("whole_boundary"):
        if len(faces) != 1:
            raise ValueError(tr("Whole boundary extends one picked face: pick just that face"))
        return {"face": faces[0], "length": values["length"], "whole_boundary": True, "mode": mode}
    edges = refs(picks, ("Edge",), objects=False)
    if len(edges) != 1:
        if not edges and len(faces) == 1:  # M7 D-B041-7: a face picked says how a face is extended
            raise ValueError(tr("pick the one boundary edge to extend across, or tick Whole boundary to extend "
                                "every edge of the picked face"))
        raise ValueError(tr("pick the one boundary edge to extend across"))
    payload = {"edge": edges[0], "mode": mode}
    until = values.get("until", "Length")
    if until == "Length":
        payload["length"] = values["length"]
    elif until == "Picked face":
        if len(faces) < 2:
            raise ValueError(tr("Picked face: pick the face to extend, then the face to extend up to"))
        payload["face"], payload["to_face"] = faces[0], faces[-1]
    else:
        point = point_of(values.get("to_point", ""), tr("Point"))  # A4-08: a picked or typed point
        if point is None:
            raise ValueError(tr("Point: pick or type one point as x, y, z in mm"))
        payload["to_point"] = point
        if faces:
            payload["face"] = faces[0]
    if until != "Picked face" and faces:
        payload["face"] = faces[0]
    return payload


def trim(picks, values):
    """The first picked body (or its faces) is trimmed by everything picked after it."""
    if not picks:
        raise ValueError(tr("pick the faces to trim, then the trimming tool"))
    first = picks[0][0]
    own = [p for p in picks if p[0] == first]
    target = refs(own, ("Face",))
    tool = refs([p for p in picks if p[0] != first], ("Face", "Edge"))
    if not target or not tool:
        raise ValueError(tr("pick the faces to trim, then a tool on another body (faces, edges or the body)"))
    payload = {"target": target, "tool": tool}
    mode = values["mode"]
    mutual = bool(values.get("mutual", False))
    if mutual:
        payload["mutual"] = True
    if mode != "Split":
        # every pick on the target is one piece, and so is every typed point (several pieces of
        # one face cannot be picked: the selection holds a face once); a mutual trim also keeps
        # (or discards) the pieces of the tool picked at a point
        points = [[mm(c) for c in p[2]] for p in own if p[2] is not None]
        if mutual:
            points += [[mm(c) for c in p[2]] for p in picks if p[0] != first and p[2] is not None]
        piece = values.get("piece")
        if piece is not None and not isinstance(piece, str) and any(float(c) != 0.0 for c in piece):
            points.append([mm(c) for c in piece])  # BUG-4203: the Piece field's picked point
        points += triples(values.get("points", ""), tr("Points"))
        if not points:
            raise ValueError(tr("%s needs a picked point on the target piece") % mode.lower())
        payload["keep" if mode.startswith("Keep") else "discard"] = points
    if not isinstance(values["direction"], str) or values["direction"] != "Normal":
        payload["direction"] = direction_of(values["direction"])
    return payload


def offset(picks, values):
    source = refs(picks, ("Face",))
    if not source:
        raise ValueError(tr("pick the faces or surface bodies to offset"))
    payload = {"source": source, "distance": values["distance"], "tolerance": values["tolerance"]}
    per_face = face_distances(values.get("face_distances", ""))
    if per_face:
        payload["face_distances"] = per_face
    return payload


def face_distances(text):
    """'Obj.Face1=2; Obj.Face3=-1.5' -> {'Obj.Face1': 2.0, 'Obj.Face3': -1.5} (mm)."""
    from foamcad.cad.number_text import list_number  # noqa: PLC0415

    out = {}
    for chunk in [c for c in str(text).split(";") if c.strip()]:
        ref, sep, value = chunk.partition("=")
        try:
            if not sep or not ref.strip():
                raise ValueError
            out[ref.strip()] = list_number(value)
        except ValueError:
            raise ValueError(tr("Per-face distances: 'Obj.FaceN=distance' pairs separated by ';', "
                             "e.g. Body.Face1=2; Body.Face2=-1")) from None
    return out


def other_side(values):
    """BUG-5150: offsets that add up below zero (a handle dragged through the face) thicken the other side: the
    same solid is Reverse direction with every offset negated."""
    def number(value):
        return float(getattr(value, "value", value))

    def negated(value):
        return type(value)(-value.value, value.unit) if hasattr(value, "unit") else -value

    if number(values["offset1"]) + number(values["offset2"]) >= 0:
        return values
    values = dict(values, offset1=negated(values["offset1"]), offset2=negated(values["offset2"]),
                  reverse=not values.get("reverse", False))
    if values.get("face_offsets"):
        values["face_offsets"] = {ref: (negated(a), negated(b)) for ref, (a, b) in values["face_offsets"].items()}
    return values


def thicken(picks, values):
    source = refs(picks, ("Face",))
    if not source:
        raise ValueError(tr("pick the faces or surface bodies to thicken"))
    if "offset1" in values:  # T2: First / Second Offset + Reverse Direction (CATIA)
        values = other_side(values)
        payload = {"source": source, "offset1": values["offset1"], "offset2": values["offset2"],
                   "reverse": bool(values.get("reverse", False)), "tolerance": values["tolerance"]}
        if str(values.get("walls", "Normal")).lower() == "direction":  # T4: flush walls in a plane
            payload["walls"] = "direction"
            payload["wall_direction"] = values["wall_direction"]
    else:
        payload = {"source": source, "thickness": values["thickness"], "side": values["side"].lower(),
                   "tolerance": values["tolerance"]}
    result = THICKEN_RESULT_KEYS.get(values.get("result", THICKEN_RESULTS[0]), "new")
    if result != "new":  # T5: add to / cut from a solid body
        target = target_name(values.get("target", ""))
        if not target:
            raise ValueError(tr("choose the solid body to %s") % (tr("add to") if result == "add" else tr("cut from")))
        payload["result"], payload["target"] = result, target
    if values.get("face_offsets") and "offset1" in values:  # T6: per-face offsets, {ref: (first, second)} in mm
        payload["face_offsets"] = {ref: [mm(first), mm(second)] for ref, (first, second) in values["face_offsets"].items()}
    return payload


def thicken_face_rows(picks, face_count=None):
    """The 'Obj.FaceN' of every picked face, for the Thicken faces table (T6).

    A whole-object pick gives all the object's faces when `face_count(name)` says how many there are."""
    rows = []
    for name, sub, _point in picks:
        if sub:
            found = [f"{name}.{sub}"] if _is(sub, ("Face",)) else []
        else:
            found = [f"{name}.Face{k + 1}" for k in range(face_count(name) if face_count else 0)]
        rows.extend(ref for ref in found if ref not in rows)
    return rows


def thicken_face_overrides(rows, cells, offset1, offset2, tolerance=1e-9):
    """{ref: (first, second)} of the table rows whose pair differs from the panel's First / Second Offset.

    `cells` is {ref: (first, second)} as typed; rows equal to the defaults follow them and are not listed."""
    return {ref: (float(cells[ref][0]), float(cells[ref][1])) for ref in rows if ref in cells
            and (abs(cells[ref][0] - offset1) > tolerance or abs(cells[ref][1] - offset2) > tolerance)}


#: Thicken's Result dropdown (T5): what the solid becomes, and the op's `result` value of each.
THICKEN_RESULTS = ("New solid", "Add to body", "Cut from body")
THICKEN_RESULT_KEYS = {"New solid": "new", "Add to body": "add", "Cut from body": "cut"}


def target_name(text):
    """'Label (Name)' from the Target dropdown -> 'Name'; a bare name stays; empty stays empty."""
    text = str(text).strip()
    return text[text.rindex("(") + 1:-1] if text.endswith(")") and "(" in text else text


#: Thicken's two presets: how a total thickness splits over the two skins.
THICKEN_PRESETS = ("One side", "Symmetric")


def thicken_preset_offsets(preset, offset1, offset2):
    """The (offset1, offset2) a preset gives for the total thickness now typed, in the inputs' unit."""
    total = offset1 + offset2
    return (total / 2, total / 2) if preset == "Symmetric" else (total, 0.0)


def thicken_preset_of(offset1, offset2, tolerance=1e-9):
    """Which preset the offsets are (``One side`` / ``Symmetric``), else ``Custom``."""
    if abs(offset2) <= tolerance:
        return "One side"
    if abs(offset1 - offset2) <= tolerance:
        return "Symmetric"
    return "Custom"


def thicken_legacy_offsets(thickness, side):
    """A pre-T2 feature's (offset1, offset2, reverse) from its Thickness and Side."""
    side = str(side).lower()
    if side == "symmetric":
        return thickness / 2, thickness / 2, False
    return thickness, 0.0, side == "reverse"


def thicken_legacy_properties(offset1, offset2, reverse, tolerance=1e-9):
    """(Thickness, Side) a pre-T2 feature can store for these offsets, or None when it cannot."""
    if abs(offset2) <= tolerance and offset1 > 0:
        return offset1, "reverse" if reverse else "normal"
    if abs(offset1 - offset2) <= tolerance and offset1 > 0 and not reverse:
        return offset1 + offset2, "symmetric"
    return None


def flipped_faces(result):
    """How many faces the op turned to match the first one, or None when it does not say."""
    def find(node, depth):
        if isinstance(node, dict):
            if "flipped_faces" in node:
                return node["flipped_faces"]
            if depth:
                for child in node.values():
                    found = find(child, depth - 1)
                    if found is not None:
                        return found
        return None

    for artifact in getattr(result, "artifacts", ()) or ():
        value = find(getattr(artifact, "payload", None), 2)
        if value is None:
            continue
        if isinstance(value, (list, tuple, set)):
            return len(value)
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    return None


def flipped_text(count):
    """The panel line for ``flipped_faces`` (empty when nothing was flipped or unknown)."""
    if not count or count < 0:
        return ""
    return trn("%d face flipped to match the first face", "%d faces flipped to match the first face",
               count) % count


def match(picks, values):
    faces = refs(picks, ("Face",))
    if len(faces) < 2:
        raise ValueError(tr("pick the face to change first, then the face (or the chain of faces) to match it to"))
    # B4 (SF-8): more than one reference face is a chain; the seam follows it face by face.
    payload = {"target": faces[0], "reference": faces[1] if len(faces) == 2 else faces[1:],
               "side": values["side"], "continuity": values["continuity"],
               "locks": [s for s in MATCH_SIDES if values["lock_" + s]]}
    scale = float(values.get("curvature_scale", 1.0))
    if scale != 1.0:
        payload["curvature_scale"] = scale
    limit = values["max_deformation"]
    if float(getattr(limit, "value", limit)) > 0:
        payload["max_deformation"] = limit
    return payload


def symmetric(picks, values):
    half = refs(picks, ("Face",))
    if not half:
        raise ValueError(tr("pick the faces or bodies of the half model"))
    payload = {"half": half, "plane": values["plane"], "continuity": values["continuity"],
               "solid": bool(values["solid"]), "tolerance": values["tolerance"],
               "locks": {s: values["lock_" + s] for s in MATCH_SIDES if values["lock_" + s] != "none"}}
    plane2 = values.get("plane2", "none")
    if plane2 != "none":
        if plane2 == values["plane"]:
            raise ValueError(tr("the second plane must differ from the mirror plane"))
        payload["plane2"] = plane2
    limit = values["max_deformation"]
    if float(getattr(limit, "value", limit)) > 0:
        payload["max_deformation"] = limit
    return payload


def _mm_moves(moves):
    """The canvas session's groups ({poles, delta in mm}) as op moves."""
    if not moves:
        raise ValueError(tr("drag a pole, or pick poles and type a move"))
    return [{"poles": g["poles"], "delta": [Quantity(c, "mm") for c in g["delta"]]} for g in moves]


def edit_curve(target, values, moves=None):
    """*moves*: the canvas session's groups; without one, Poles and Move X/Y/Z."""
    action = EDIT_ACTIONS[values["action"]]
    payload = {"target": target, "action": action}
    if action == "move_poles" and moves is not None:
        payload["moves"] = _mm_moves(moves)
    elif action == "move_poles":
        poles = numbers(values["poles"], tr("Poles"))
        if not poles or any(p != int(p) or p < 1 for p in poles):
            raise ValueError(tr("Poles lists 1-based pole numbers, e.g. 2, 3"))
        payload["poles"] = [int(p) for p in poles]
        payload["delta"] = [values["dx"], values["dy"], values["dz"]]
    if action == "move_poles":
        ends = [values["preserve_start"], values["preserve_end"]]
        if ends != ["none", "none"]:
            payload["preserve"] = ends
    elif action == "insert_knot":
        payload.update(parameter=float(values["parameter"]), multiplicity=int(values["multiplicity"]))
    elif action == "remove_knot":
        payload.update(knot=int(values["knot"]), tolerance=values["tolerance"])
    elif action == "set_weights":
        weights = weights_text(values.get("weights", ""))
        if not weights:
            raise ValueError(tr("type the weight (one number, or one per listed pole)"))
        poles = numbers(values["poles"], tr("Poles")) if str(values.get("poles", "")).strip() else []
        if any(p != int(p) or p < 1 for p in poles):
            raise ValueError(tr("Poles lists 1-based pole numbers, e.g. 2, 3"))
        if poles:
            payload["poles"] = [int(p) for p in poles]
        payload["weights"] = weights
    else:
        payload["degree"] = int(values["degree"])
    return payload


SURFACE_EDIT_ACTIONS = {"Move poles": "move_poles", "Insert knot": "insert_knot",
                        "Remove knot": "remove_knot", "Raise degree": "raise_degree",
                        "Reduce degree": "reduce_degree", "Set weights": "set_weights"}
#: The panel fields each Edit Surface action reads (the rest are hidden).
SURFACE_EDIT_FIELDS = {"move_poles": ("mode", "poles", "dx", "dy", "dz", "distance", "lock_u0", "lock_u1",
                                      "lock_v0", "lock_v1", "symmetry"),
                       "insert_knot": ("direction", "parameter", "multiplicity"),
                       "remove_knot": ("direction", "knot", "tolerance", "lock_u0", "lock_u1", "lock_v0", "lock_v1"),
                       "raise_degree": ("u_degree", "v_degree"),
                       "reduce_degree": ("u_degree", "v_degree", "tolerance", "lock_u0", "lock_u1", "lock_v0",
                                         "lock_v1"),
                       "set_weights": ("poles", "weights")}
LOCK_SIDES = ("u0", "u1", "v0", "v1")


def surface_locks(values):
    """{side: level} of the lock fields that are not 'none'."""
    return {side: values["lock_" + side] for side in LOCK_SIDES if values.get("lock_" + side, "none") != "none"}


def _length(value):
    return float(value)  # BUG-2427: a Quantity reads in mm, whatever unit the field showed


def edit_surface(target, values, moves=None, grid=None):
    """*moves*: the canvas session's groups; without one, Poles with Move X/Y/Z and Along normal."""
    action = SURFACE_EDIT_ACTIONS[values["action"]]
    payload = {"target": target, "action": action}
    if action == "move_poles":
        if moves is not None:
            payload["moves"] = _mm_moves(moves)
        else:
            try:
                poles = grid_poles(values["poles"], *(grid or (10 ** 6, 10 ** 6)))
            except ValueError:
                poles = None
            if not poles:
                raise ValueError(tr("Poles lists 1-based i,j pairs separated by ';', e.g. 2,3; 3,3 "
                                 "(or 'row N' / 'col N')"))
            groups = []
            delta = [values["dx"], values["dy"], values["dz"]]
            if any(_length(c) for c in delta):
                groups.append({"poles": poles, "delta": delta})
            if _length(values["distance"]):
                groups.append({"poles": poles, "normal": values["distance"]})
            if not groups:
                raise ValueError(tr("type a move, or drag a pole"))
            payload["moves"] = groups
        locks = surface_locks(values)
        if locks:
            payload["locks"] = locks
        if values.get("symmetry", "none") != "none":
            payload["symmetry"] = values["symmetry"]
    elif action == "insert_knot":
        payload.update(direction=values["direction"], parameter=float(values["parameter"]),
                       multiplicity=int(values["multiplicity"]))
    elif action == "remove_knot":
        payload.update(direction=values["direction"], knot=int(values["knot"]), tolerance=mm(values["tolerance"]))
        payload.update({"locks": surface_locks(values)} if surface_locks(values) else {})  # BUG-932
    elif action == "set_weights":
        weights = weights_text(values.get("weights", ""))
        if not weights:
            raise ValueError(tr("type the weight (one number, or one per listed pole)"))
        poles = grid_poles(values["poles"], *(grid or (10 ** 6, 10 ** 6)))
        if not poles:
            raise ValueError(tr("list the poles to weight: i,j pairs, 'row N' or 'col N'"))
        payload.update(poles=poles, weights=weights)
    elif action == "reduce_degree":
        payload.update(u_degree=int(values["u_degree"]), v_degree=int(values["v_degree"]),
                       tolerance=mm(values["tolerance"]))
        payload.update({"locks": surface_locks(values)} if surface_locks(values) else {})  # BUG-932
    else:
        payload.update(u_degree=int(values["u_degree"]), v_degree=int(values["v_degree"]))
    return payload


# ------------------------------------------------------------------ analyse


def curve_analysis(picks, values):
    if not picks:
        raise ValueError(tr("pick a curve, its edges, or a body"))
    name = picks[0][0]
    edges = [int(sub[4:]) for n, sub, _ in picks if n == name and _is(sub, ("Edge",))]
    names = list(dict.fromkeys(n for n, _, _ in picks))
    payload = {"target": name, "samples": int(values["samples"]), "tolerance": values["tolerance"],
               "angle_tolerance": values["angle_tolerance"],
               "curvature_tolerance": float(values["curvature_tolerance"])}
    if len(names) > 1:  # M7 D-B044-8: several curves are analysed together, the joins between them too
        payload["target"] = [ref for n in names for ref in (
            [f"{n}.{sub}" for m, sub, _ in picks if m == n and _is(sub, ("Edge",))] or [n])]
    elif len(edges) == 1:
        payload["target"] = f"{name}.Edge{edges[0]}"
    elif edges:
        payload["edges"] = sorted(set(edges))
    return payload


def continuity(picks, values):
    edges, faces = refs(picks, ("Edge",), objects=False), refs(picks, ("Face",), objects=False)
    payload = {"g0_tolerance": values["g0_tolerance"], "g1_tolerance": values["g1_tolerance"],
               "stations": int(values["stations"]), "worst": int(values["worst"]),
               "g2_absolute_per_mm": float(values["g2_absolute_per_mm"]),
               "g2_relative": float(values["g2_relative"]), "search_tolerance": values["search_tolerance"],
               "refine_levels": int(values["refine_levels"])}
    if len(edges) == 1 and not faces:
        payload["edge"] = edges[0]
    elif len(faces) == 2 and not edges:
        payload["first"], payload["second"] = faces
    else:
        raise ValueError(tr("pick the shared seam edge, or the two faces either side of it"))
    return payload


def deviation(picks, values):
    found = refs(picks, ("Face",))
    if len(found) != 2:
        raise ValueError(tr("pick the surface to check first, then the reference (face, body or mesh)"))
    payload = {"target": found[0], "reference": found[1], "samples": int(values["samples"]),
               "worst": int(values["worst"])}
    if values.get("best_fit"):
        payload["best_fit"] = True
    limit = values["tolerance"]
    if float(getattr(limit, "value", limit)) > 0:
        payload["tolerance"] = limit
    return payload


# ------------------------------------------------------------------- B4: SF-9 surface body tools

TRANSFORM_MODES = ("Move", "Rotate", "Scale")
DEFORM_MODES = ("Bend", "Twist", "Lattice")


def _centre(values):
    """None (the bounding-box centre) unless 'Centre at a point' is ticked; then the point (A4-08).
    A form without the tick box gives the centre as 'x, y, z' text, '' for the bounding-box centre."""
    if values.get("center_at") is False:
        return None
    return point_of(values.get("center", ""), tr("Centre"))


def in_target_frame(payload, into, points=(), vectors=(), directions=()):
    """BUG-2494 / BUG-2495: `payload`'s world numbers (a view pick, a move typed along the world axes the view
    shows) as the op reads them. `into` is None when the targets sit in different frames: the numbers stay world
    ones and the payload says ``frame="world"``. Otherwise it maps ``(point, direction)`` x, y, z tuples (either
    None) into the targets' one frame (`partdesign.into_frame`): each `points` key is moved and turned, each
    `vectors` key (a displacement) only turned; lengths stay mm. Each `directions` key (a unit vector, plain
    numbers) is only turned and stays plain numbers. A `points` key may hold a list of points (Trim's pieces), a
    `vectors` key a list of ``{"index", "offset"}`` (Deform's lattice handles)."""
    if into is None:
        payload["frame"] = "world"
        return payload

    def floats(value):
        return tuple(mm(c).value for c in value)

    def moved(value):
        if value and isinstance(value[0], (list, tuple)):
            return [moved(point) for point in value]
        return [mm(c) for c in into(floats(value), None)[0]]

    def turned(value):
        if value and isinstance(value[0], dict):
            return [dict(handle, offset=turned(handle["offset"])) for handle in value]
        return [mm(c) for c in into(None, floats(value))[1]]

    for key in points:
        if payload.get(key) is not None:
            payload[key] = moved(payload[key])
    for key in vectors:
        if payload.get(key) is not None:
            payload[key] = turned(payload[key])
    for key in directions:
        if payload.get(key) is not None:
            payload[key] = [round(float(c), 12) for c in into(None, tuple(float(c) for c in payload[key]))[1]]
    return payload


def surface_transform(picks, values):
    source = refs(picks, ("Face",))
    if not source:
        raise ValueError(tr("pick the surface bodies or faces to move, rotate or scale"))
    mode = values["mode"].lower()
    payload = {"source": source, "mode": mode, "copy": bool(values["copy"])}
    if mode == "move":
        payload["offset"] = [mm(values[k]) for k in ("dx", "dy", "dz")]
        if not any(abs(float(getattr(c, "value", c))) > 0 for c in payload["offset"]):
            raise ValueError(tr("Move: give a distance in X, Y or Z"))
    elif mode == "rotate":
        payload["angle"] = values["angle"]
        payload["axis"] = direction_of(values["axis"])
    else:
        sx, sy, sz = (float(values[k]) for k in ("scale_x", "scale_y", "scale_z"))
        factor = float(values["factor"])
        payload["factor"] = factor if not (sx or sy or sz) else [sx or factor, sy or factor, sz or factor]
    centre = _centre(values)
    if centre is not None and mode != "move":
        payload["center"] = centre
    return payload


def surface_fair(picks, values):
    source = refs(picks, ("Face",))
    if not source:
        raise ValueError(tr("pick the surface faces or bodies to fair"))
    return {"source": source, "hold": values["hold"], "max_deviation": values["max_deviation"]}


def lattice_handles(text):
    """'1,1,1: 0,0,5; 2,1,1: 0,0,-3' -> [{'index': [1,1,1], 'offset': [0,0,5 mm]}, ...]."""
    out = []
    for chunk in (c for c in str(text).split(";") if c.strip()):
        index, sep, offset = chunk.partition(":")
        try:
            i = [int(float(x)) for x in index.replace(",", " ").split()]
        except ValueError:
            i = []
        d = numbers(offset, tr("Handles")) if sep else []
        if len(i) != 3 or len(d) != 3:
            raise ValueError(tr("Handles: 'i, j, k: dx, dy, dz' pairs separated by ';' (0-based indices, mm), "
                             "e.g. 1, 1, 1: 0, 0, 5"))
        out.append({"index": i, "offset": [mm(v) for v in d]})
    return out


def lattice_point(low, size, counts, index):
    """World position of lattice control point ``index`` (0-based i, j, k) of a lattice over a box.

    ``low`` and ``size`` are the box minimum corner and edge lengths, ``counts`` the points per axis; an
    index beyond the lattice is clamped to its last point (D7: where the Deform handles sit).
    """
    out = []
    for axis in range(3):
        last = max(int(counts[axis]) - 1, 1)
        fraction = min(max(int(index[axis]), 0), last) / last
        out.append(low[axis] + fraction * size[axis])
    return tuple(out)


def surface_deform(picks, values):
    source = refs(picks, ("Face",))
    if not source:
        raise ValueError(tr("pick the surface bodies or faces to deform"))
    mode = values["mode"].lower()
    payload = {"source": source, "mode": mode, "tolerance": values["tolerance"]}
    if mode == "lattice":
        counts = [int(round(c)) for c in numbers(values["lattice"], tr("Lattice"))]
        if len(counts) != 3:
            raise ValueError(tr("Lattice is three counts: nx, ny, nz (2 to 8)"))
        payload["lattice"] = counts
        payload["handles"] = lattice_handles(values["handles"])
        shift = [mm(values.get(k, 0.0)) for k in ("shift_x", "shift_y", "shift_z")]
        if any(abs(float(c.value)) > 0 for c in shift):  # D7: the dragged active point, added last
            payload["handles"].append({"index": [int(values.get(k, 1)) for k in ("point_i", "point_j", "point_k")],
                                       "offset": shift})
        if not payload["handles"]:
            raise ValueError(tr("Lattice: drag a control point (Point i, j, k and the Shift fields) or type at "
                             "least one handle under Handles, e.g. 1, 1, 1: 0, 0, 5"))
    else:
        payload["angle"] = values["angle"]
        payload["length"] = values["length"]
        payload["axis"] = direction_of(values["axis"])
        if mode == "bend":
            payload["direction"] = direction_of(values["direction"])
            a, d = payload["axis"], payload["direction"]
            dot = sum(x * y for x, y in zip(a, d))
            if abs(dot) >= (1.0 - 1e-9) * (sum(x * x for x in a) * sum(y * y for y in d)) ** 0.5:
                raise ValueError(tr("Bend: the direction must differ from the axis"))
    centre = _centre(values)
    if centre is not None:
        payload["center"] = centre
    return payload


def surface_flatten(picks, values):
    faces = refs(picks, ("Face",))
    if len(faces) != 1:
        raise ValueError(tr("pick exactly one face to flatten"))
    payload = {"source": faces[0], "max_distortion": float(values["max_distortion"]), "tolerance": values["tolerance"]}
    seams = refs(picks, ("Edge",), objects=False)  # picked edges beside the face are the seams it opens along
    if seams:
        payload["seams"] = seams
    if int(values.get("auto_seams", 0)):
        payload["auto_seams"] = int(values["auto_seams"])
    return payload


# ------------------------------------------------------------------ re-edit (PLAN-021 A2-07 / A4-11)
#
# A recorded Surface result (1CD: `replay_feature.RECORDED_OPERATIONS`, `Operation` + `Params`) re-opens in
# lane 3A's feature editor (`Gui/feature_edit.register_editor`). These two helpers turn the stored record into
# form fields and the form's values back into the record's own types; the form re-runs the operation.

#: Stored parameters whose 3-number list is a direction (else a 3-list is a point).
EDIT_DIRECTION_KEYS = ("direction", "axis", "target_direction")
#: Stored parameters that are points, and displacements, in the frame of the operation's targets.
EDIT_POINT_KEYS = ("center", "point", "to_point", "keep", "discard")
EDIT_VECTOR_KEYS = ("offset", "handles")


def surface_edit_ops(surface_ops, recorded):
    """The recorded operations that a Surface-tab tool runs, in the record table's order."""
    return tuple(op for op in recorded if op in set(surface_ops))


def reference_params(spec):
    """Names of the declared parameters (`{name: ParamSpec}`) that take object or element references."""
    return tuple(name for name, item in spec.items()
                 if "an object name" in repr(item.type) or '"Object.Face3"' in repr(item.type))


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def edit_plan(record, references):
    """``[(name, kind, default, limit)]``: a form field per stored value that one can show.

    References become pick boxes (one ref: limit 1; a list: any number); a 3-number list is a direction
    (named in `EDIT_DIRECTION_KEYS`) or a point in mm; Quantities, booleans, numbers and text are their own
    kinds. Anything else (point lists, nested tables) stays as stored and is sent back unchanged.
    """
    plan = []
    for name, value in record.items():
        if name == "name":
            continue
        if name in references and isinstance(value, str):
            plan.append((name, "pick", value, 1))
        elif name in references and isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
            plan.append((name, "pick", tuple(value), 0))
        elif isinstance(value, (list, tuple)) and len(value) == 3 and all(_number(v) for v in value) \
                and name in EDIT_DIRECTION_KEYS:
            plan.append((name, "direction", tuple(float(v) for v in value), None))
        elif isinstance(value, (list, tuple)) and len(value) == 3 \
                and (all(_number(v) for v in value) or all(hasattr(v, "unit") for v in value)):
            plan.append((name, "point", tuple(float(v) for v in value), None))  # mm (BUG-2427)
        elif hasattr(value, "unit"):
            kind = "angle" if str(value.unit) in ("deg", "rad", "°") else "length"
            plan.append((name, kind, float(value), None))  # mm / deg, as the field takes it (BUG-2427)
        elif isinstance(value, bool):
            plan.append((name, "bool", value, None))
        elif isinstance(value, int):
            plan.append((name, "int", value, None))
        elif isinstance(value, float):
            plan.append((name, "number", value, None))
        elif isinstance(value, str):
            plan.append((name, "text", value, None))
    return plan


def edit_params(plan, record, values):
    """The stored record with the form's *values* put back in the types the record holds."""
    out = dict(record)
    for name, kind, _default, _limit in plan:
        value, given = values[name], record[name]
        if kind == "pick":
            text = pick_text(value) if isinstance(value, (list, tuple)) else str(value or "")
            out[name] = [r for r in text.replace(",", " ").split() if r] if isinstance(given, (list, tuple)) \
                else text.strip()
        elif kind == "direction":
            out[name] = [float(c) for c in value]
        elif kind == "point":
            out[name] = ([Quantity(float(c), "mm") for c in value] if hasattr(given[0], "unit")
                         else [float(c) for c in value])
        elif hasattr(given, "unit"):
            out[name] = value if isinstance(value, Quantity) else Quantity(  # BUG-2427: keep the field's unit
                float(value), "deg" if kind == "angle" else "mm")
        else:
            out[name] = value
    return out


def edit_in_model(record, out_of):
    """F-21-1: the stored *record* with its points, displacements and directions as the model's numbers: what the
    edit form shows. `out_of` maps ``(point, direction)`` out of the targets' one frame, as `in_target_frame`'s
    `into` maps into it."""
    return in_target_frame(dict(record), out_of, EDIT_POINT_KEYS, EDIT_VECTOR_KEYS, EDIT_DIRECTION_KEYS)


def edit_out_of_model(plan, record, params, into, same):
    """The edited *params* (the model's numbers, `edit_params`) as the operation reads them (`in_target_frame`).
    `same`: the targets still stand in the frame the form was opened in; a value nobody changed then goes back as
    stored, digit for digit (a form field rounds a point to 4 decimals)."""
    shown = {name: default for name, _kind, default, _limit in plan}

    def untouched(name):
        if name not in shown:
            return True
        limit = 1e-9 if name in EDIT_DIRECTION_KEYS else 6e-5
        return all(abs(float(getattr(a, "value", a)) - float(b)) < limit for a, b in zip(params[name], shown[name]))

    keys = [k for k in EDIT_POINT_KEYS + EDIT_VECTOR_KEYS + EDIT_DIRECTION_KEYS if params.get(k) is not None]
    kept = {k: record[k] for k in keys if same and untouched(k)}
    return dict(in_target_frame(dict(params), into, EDIT_POINT_KEYS, EDIT_VECTOR_KEYS, EDIT_DIRECTION_KEYS), **kept)


def pick_text(value):
    return " ".join(str(v) for v in value)
