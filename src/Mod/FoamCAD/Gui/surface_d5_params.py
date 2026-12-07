# SPDX-License-Identifier: LGPL-2.1-or-later
"""D5 (SF-1, SF-2, SF-3, SF-6, SF-8, SF-10, SF-11): what the D5 curve / surface tools send to their facade ops -- pure.

Same contract as ``surface_params``: a pick is ``(object name, sub-element or "", point or None)`` in pick
order; a builder raises ValueError with a sentence the panel shows when the picks or values cannot make a
valid request.
"""

from __future__ import annotations

import math

try:
    from .surface_params import DIRECTIONS, _is, direction_of, mm, numbers, refs, weights_text  # noqa: F401
except ImportError:  # pragma: no cover - FoamCAD flat import path
    from surface_params import DIRECTIONS, _is, direction_of, mm, numbers, refs, weights_text  # type: ignore  # noqa: F401
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

OFFSET_MODES = ("Planar", "On surface")
TRIM_KEEPS = ("Start", "End", "Between", "Inside", "Outside", "Nearest the picked point")
TRIM_KEY = {"Nearest the picked point": "point"}  # i18n-ok: choice value -> facade code
BUILD_MODES = ("Auto", "Loft", "Sweep", "Two-rail sweep", "Fill", "Network")
#: Axis names offered for planar offsets and mesh sections.
AXIS_NORMALS = {"X": [1.0, 0.0, 0.0], "Y": [0.0, 1.0, 0.0], "Z": [0.0, 0.0, 1.0]}
PROJECT_MODES = ("Direction", "Normal", "Curve")
#: BUG-3030: Offset Curve's familiar opening distance (mm), shrunk to fit a small curve.
OFFSET_DISTANCE = 5.0
OFFSET_FIT = 0.25  # at most this share of the curve's width


def curve_width(extents):
    """The width an inward offset can use up: the middle of the curve's bounding-box extents (a 20 x 5 rectangle
    -> 5; a straight line -> 0, which never collapses)."""
    sizes = sorted(float(e) for e in extents)
    return sizes[len(sizes) // 2] if sizes else 0.0


def _curve_ref(picks, what):
    """The one curve picked: 'Obj.EdgeN', or the whole object when no edge is named."""
    found = refs(picks, ("Edge",))
    if len(found) != 1:
        raise ValueError(tr("pick one curve (an edge or a curve object) %s; %d picked") % (what, len(found)))
    return found[0]


def offset_curve(picks, values):
    mode = values["mode"]
    if mode == OFFSET_MODES[1]:
        faces = refs(picks, ("Face",), objects=False)
        edges = refs(picks, ("Edge",))
        if len(faces) != 1 or len(edges) != 1:
            raise ValueError(tr("an offset on a surface needs one curve and the one face it lies on"))
        payload = {"source": edges[0], "face": faces[0], "mode": "surface"}
    else:
        payload = {"source": _curve_ref([p for p in picks if not _is(p[1], ("Face",))], tr("to offset")),
                   "mode": "planar"}
        if values.get("normal", "Auto") != "Auto":
            payload["normal"] = AXIS_NORMALS[values["normal"]]
    payload["distance"] = mm(values["distance"])
    return payload


def trim_curve(picks, values):
    curves = refs(picks, ("Edge",))
    faces = refs(picks, ("Face",), objects=False)
    keep = TRIM_KEY.get(values["keep"], values["keep"].lower())
    if keep in ("inside", "outside"):
        if len(curves) != 1 or len(faces) != 1:
            raise ValueError(tr("%s a face: pick the curve, then the face that bounds it") % keep.capitalize())
        return {"source": curves[0], "boundary": faces[0], "keep": keep}
    if len(curves) != 2 or faces:
        raise ValueError(tr("pick the curve to trim, then the curve that cuts it"))
    payload = {"source": curves[0], "boundary": curves[1], "keep": keep,
               "tolerance": mm(values["tolerance"])}
    if keep == "point":
        source = curves[0].partition(".")
        point = next((p[2] for p in picks if p[2] is not None and p[0] == source[0]), None)
        if point is None:
            raise ValueError(tr("pick the piece to keep by clicking on the curve to trim (the click position is "
                                "used)"))
        payload["point"] = [mm(c) for c in point]
    return payload


def uv_fraction(uv, box):
    """(u, v) as fractions 0..1 of the face's parameter box (u0, u1, v0, v1), clamped (BUG-1060 clicks)."""
    u0, u1, v0, v1 = box
    def frac(x, lo, hi):
        return min(max((x - lo) / (hi - lo), 0.0), 1.0) if hi > lo else 0.0
    return frac(uv[0], u0, u1), frac(uv[1], v0, v1)


def on_surface(picks, values):
    faces = refs(picks, ("Face",), objects=False)
    if len(faces) != 1:
        raise ValueError(tr("pick the one face the curve lies on"))
    payload = {"face": faces[0], "closed": bool(values["closed"])}
    text = str(values.get("uv", "")).strip()
    if text:
        rows = [numbers(chunk, tr("UV")) for chunk in text.split(";") if chunk.strip()]
        if any(len(r) != 2 or not all(0.0 <= c <= 1.0 for c in r) for r in rows):
            raise ValueError(tr("UV points are u, v fractions between 0 and 1; separate points with ';'"))
        payload["uv"] = rows
    else:
        points = [p[2] for p in picks if p[2] is not None and p[1].startswith("Face")]
        if len(points) < 2:
            raise ValueError(tr("click two or more points on the face, or type UV points as u, v; u, v"))
        payload["points"] = [[mm(c) for c in p] for p in points]
    if len(payload.get("uv", payload.get("points", ()))) < 2:
        raise ValueError(tr("a curve on a surface needs two or more points"))
    return payload


def mesh_section(picks, values):
    owners = []
    for name, _sub, _p in picks:
        if name not in owners:
            owners.append(name)
    if len(owners) != 1:
        raise ValueError(tr("pick the one mesh (or body) to cut; %d picked") % len(owners))
    stations = numbers(values["stations"], tr("Stations"))
    if not stations:
        raise ValueError(tr("type one or more stations, e.g. 10, 20, 30"))
    return {"source": owners[0], "axis": values["axis"], "stations": [mm(s) for s in stations],
            "smooth": bool(values["smooth"])}


def sweep2(picks, values):
    curves = refs(picks, ("Edge",))
    if len(curves) != 3:
        raise ValueError(tr("pick the profile, then rail 1, then rail 2; %d picked") % len(curves))
    profile, rail1, rail2 = curves
    return {"profile": profile, "rail1": rail1, "rail2": rail2, "stations": int(values["stations"]),
            "tolerance": mm(values["tolerance"])}


# ----------------------------------------------------------------- R2-C1: surface from curves


def detect_mode(facts, tol=1e-3):
    """The build a set of picked curves most plausibly asks for, and a sentence saying why.

    *facts* is a list of ``{"ref", "closed", "ends": (p0, p1)}`` in pick order. The mode is one of
    'Loft', 'Sweep', 'Two-rail sweep', 'Fill', 'Network'.
    """
    n = len(facts)
    if n == 0:
        raise ValueError(tr("pick the curves: edges or curve objects"))
    if n == 1:
        if facts[0]["closed"]:
            return "Fill", tr("one closed curve bounds a patch")  # i18n-ok: mode code
        raise ValueError(tr("one open curve cannot make a surface; pick more curves, or a closed one"))

    def touches(a, b):
        return any(math.dist(p, q) <= tol for p in a["ends"] for q in b["ends"])

    if all(f["closed"] for f in facts):
        return "Loft", tr("closed curves are loft sections")  # i18n-ok: mode code
    links = {i: [j for j in range(n) if j != i and touches(facts[i], facts[j])] for i in range(n)}
    if n == 3:
        for i in range(n):
            if len(links[i]) == 2 and not touches(facts[(i + 1) % 3], facts[(i + 2) % 3]):
                return "Two-rail sweep", tr(  # i18n-ok: mode code
                    "%s touches both of the others: a profile between two rails") % facts[i]["ref"]
    if n == 2 and links[0]:
        return "Sweep", tr("the first curve starts on the second: a profile along a path")  # i18n-ok: mode code
    if 2 <= n <= 4 and all(len(links[i]) >= 2 for i in range(n)):
        return "Network", tr("the curves form a closed ring")  # i18n-ok: mode code
    if n == 2 and not links[0] and not links[1]:
        return "Loft", tr("two separate curves are loft sections")  # i18n-ok: mode code
    return "Loft", tr("separate open curves are loft sections, in pick order")  # i18n-ok: mode code


#: CAD.SURFACE.NETWORK's own max_degree default (Constrained fill); the panel sends only another value.
NETWORK_MAX_DEGREE = 8


def from_curves(picks, values, facts=None):
    """(operation id, payload, mode) for the chosen (or detected) build."""
    curves = refs(picks, ("Edge",))
    mode = values.get("build", "Auto")
    if mode == "Auto":
        if facts is None:
            raise ValueError(tr("the curve ends are needed to choose the build; pick the build by hand"))
        mode, _why = detect_mode(facts)
    if mode == "Fill" and len(curves) == 1:
        return "CAD.SURFACE.FILL", {"boundary": curves[0].partition(".")[0]}, mode
    if len(curves) < 2:
        raise ValueError(tr("pick two or more curves"))
    if mode == "Loft":
        return "CAD.LOFT", {"sections": [c.partition(".")[0] for c in curves], "solid": False, "ruled": bool(values.get("ruled", False))}, mode
    if mode == "Sweep":
        if len(curves) != 2:
            raise ValueError(tr("a sweep takes the profile, then the path; %d picked") % len(curves))
        owner, _, sub = curves[1].partition(".")
        payload = {"profile": curves[0], "path": owner, "solid": False, "mode": "corrected"}
        if sub:
            payload["path_edges"] = [int(sub[4:])]
        return "CAD.SWEEP", payload, mode
    if mode == "Two-rail sweep":
        return "CAD.SURFACE.SWEEP2", sweep2(picks, {"stations": int(values.get("stations", 33)),
                                                    "tolerance": values.get("tolerance", 0.05)}), mode
    if mode == "Fill":
        return "CAD.SURFACE.FILL", {"method": "filling", "boundaries": curves}, mode
    if mode == "Network":
        if not 2 <= len(curves) <= 4:
            raise ValueError(tr("a network boundary takes 2 to 4 curves; %d picked") % len(curves))
        fill = str(values.get("fill_type") or "Stretch").lower()  # BUG-3376: the panel's Fill type
        payload = {"boundaries": curves, "fill_type": fill}
        degree = int(values.get("max_degree", NETWORK_MAX_DEGREE) or NETWORK_MAX_DEGREE)
        if fill == "constrained" and degree != NETWORK_MAX_DEGREE:  # BUG-3491: the Constrained fill's limit
            payload["max_degree"] = degree
        return "CAD.SURFACE.NETWORK", payload, mode
    raise ValueError(tr("unknown build %r") % mode)  # i18n-ok: codes in a programming-error message


# ----------------------------------------------------------------- weights (R2-B1, R2-B2, R2-m56)


def tolerance(picks, values):
    owners = []
    for name, sub, _p in picks:
        ref = name + ("." + sub if sub.startswith("Face") else "")
        if ref not in owners:
            owners.append(ref)
    if len(owners) != 1:
        raise ValueError(tr("pick the one body or face to report; %d picked") % len(owners))
    return {"target": owners[0], "limit": mm(values["limit"]), "worst": int(values["worst"])}


def project_curve(picks, values):
    """CAD.CURVE.PROJECT mode=curve: the first pick is the curve, the second the curve it is projected onto."""
    curves = refs(picks, ("Edge",))
    if len(curves) != 2:
        raise ValueError(tr("pick the curve to project, then the curve to project it onto; %d picked") % len(curves))
    return {"source": curves[0], "target": curves[1], "mode": "curve",
            "direction": direction_of(values["direction"]),
            "target_direction": direction_of(values["target_direction"])}
