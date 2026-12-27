# SPDX-License-Identifier: LGPL-2.1-or-later
"""THICKEN output whose own `Shape.Volume` is right (BUG-312, BUG-299, BUG-287).

A verified thickened solid is exact, but `Shape.Volume` (and `Face.Area`) of it can still be wrong
because OCCT integrates two kinds of face at a fixed, low order:

- a `Part::GeomOffsetSurface` skin ignores the knots of its basis surface (Porsche roof, 1 mm:
  4,173,077 against 4,054,536 mm3, +2.9 %); and
- a face bounded by a long B-spline edge integrates that edge in a few spans (a 207-knot edge on the
  Porsche rear plane: 300,856 against 276,137 mm3).

`finish` repairs both on the finished solid and keeps the repair only if it is right:

1. each offset skin is approximated by a B-spline over its basis surface's own (u, v) domain
   (`offset_fit`) and the face is rebuilt on it with the same trim, so the boundary stays valid;
2. every B-spline edge is split at its knots, at most `EDGE_KNOTS` knots to a piece (the solid keeps its
   faces; only its edges are cut).

The result is used only if it is one valid closed solid, its adaptive volume equals the original's, and
its `Shape.Volume` is at least twice as near to that volume as the original's was. Otherwise the original comes back
with the reason. `volume_mm3` of a THICKEN report is always the adaptive volume; this makes the solid's
own number agree with it.

It runs only where it can help and where its cost is wanted (fix round 3, lead decision): the solid has
an offset-surface skin (the edge cut alone never fixed a long-edge face, KNOWN_ISSUES ISSUE-50 (c)), its
`Shape.Volume` is more than `TRIGGER` off, and the call is not a live preview (`preview()`).
"""

from __future__ import annotations

import contextlib
import time

from . import offset_fit
from .safe_solid import has_shell, solid_from_shell

#: A solid whose `Shape.Volume` is within this relative gap of the adaptive volume is left alone.
TRIGGER = 1e-3
#: At most this many inner knots of a B-spline edge to a piece (2 gave 0.013 % on the Porsche roof, 8 gave 0.11 %).
EDGE_KNOTS = 2
#: The adaptive volume of the finished solid may differ from the original's by this relative amount.
VOLUME_SAME = 2e-5
#: The fitted skins deviate from the exact offset by at most this share of the THICKEN tolerance.
FIT_SHARE = 0.1
#: A rebuilt face keeps its area within this relative amount (the area is of the trimmed face).
AREA_SAME = 1e-3


_previewing = 0


def previewing() -> bool:
    """BUG-3756: whether the running edit is a live exact preview (inside `preview()`)."""
    return _previewing > 0


@contextlib.contextmanager
def preview():
    """Inside it `finish` does nothing: a live preview shows the solid, not its `Shape.Volume`."""
    global _previewing
    _previewing += 1
    try:
        yield
    finally:
        _previewing -= 1


def _foamcad():
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415
    return FoamApp, Part


def _adaptive(shape):
    from .volume import volume  # noqa: PLC0415
    return float(volume(shape))


def split_at_knots(solid, per=EDGE_KNOTS):
    """(solid, vertices added): every B-spline edge cut at its own knots, `per` inner knots to a piece."""
    _, Part = _foamcad()
    vertices, seen = [], set()
    for e in solid.Edges:
        if e.hashCode() in seen or e.Degenerated or e.Curve.TypeId != "Part::GeomBSplineCurve":
            continue
        seen.add(e.hashCode())
        inner = [k for k in e.Curve.getKnots() if e.FirstParameter < k < e.LastParameter]
        vertices += [Part.Vertex(e.valueAt(inner[i])) for i in range(per, len(inner), per)]
    if not vertices:
        return solid, 0
    fused = solid.generalFuse(vertices, 1e-6)[0]
    if len(fused.Solids) != 1 or not fused.isValid():
        return solid, 0
    return fused.Solids[0], len(vertices)


def split_robust(solid):
    """(solid, vertices added, note): `split_at_knots` at 2, then 4 and 8 knots to a piece when OCCT's
    general fuse fails or gives no valid solid (it did on the Porsche roof, 2 mm reverse); the solid
    uncut, with the reason, when none works -- the refit alone already brings `Shape.Volume` near."""
    note = ""
    for per in (EDGE_KNOTS, 2 * EDGE_KNOTS, 4 * EDGE_KNOTS):
        try:
            out, cuts = split_at_knots(solid, per)
        except Exception as exc:  # noqa: BLE001 - "GeneralFuse failed" is a CADKernelError
            note = f"{type(exc).__name__}: {exc}"
            continue
        if cuts:
            return out, cuts, ""
        note = f"no cut at {per} knots to a piece (no B-spline edge, or the fuse gave no valid solid)"
    return solid, 0, note


def refit_skins(solid, fit_tolerance):
    """(solid, faces refitted, largest fit deviation mm, reasons): the offset skins on B-splines."""
    _, Part = _foamcad()
    swaps, worst, why = [], 0.0, []
    for face in solid.Faces:
        if face.Surface.TypeId != "Part::GeomOffsetSurface":
            continue
        new, dev = offset_fit.refit_face(face, fit_tolerance)
        if new is None:
            why.append(str(dev))
        elif abs(new.Area - face.Area) > AREA_SAME * face.Area or not new.isValid():
            why.append(f"the rebuilt face is not the face (area {new.Area:.6g} against {face.Area:.6g})")
        else:
            swaps.append((face, new))
            worst = max(worst, dev)
    if not swaps:
        return solid, 0, 0.0, why
    return solid.replaceShape(swaps), len(swaps), worst, why


def finish(solid, tolerance, exact=None):
    """(solid, info): `solid` with offset skins as B-splines and edges cut at their knots when that makes
    its `Shape.Volume` right; `info` says what was done (always a dict, `applied` tells). `exact` is the
    adaptive volume when the caller has it."""
    t0 = time.perf_counter()
    skip = ("live preview: Shape.Volume is not finished" if _previewing else
            "no offset-surface skin: the edge cut alone does not help"
            if not any(f.Surface.TypeId == "Part::GeomOffsetSurface" for f in solid.Faces) else "")
    exact = None if exact is None and skip else _adaptive(solid) if exact is None else float(exact)
    raw = float(solid.Volume)
    gap = abs(raw - exact) / exact if exact else None
    info = {"applied": False, "shape_volume_mm3": raw, "shape_volume_gap": gap}
    if skip:
        info["reason"] = skip
        return solid, info
    if not exact or gap <= TRIGGER:
        info["reason"] = "Shape.Volume already agrees with the adaptive volume"
        return solid, info
    try:
        out, refit, dev, why = refit_skins(solid, tolerance * FIT_SHARE)
        out, cuts, cut_note = split_robust(out)
        info.update(refit_faces=refit, refit_deviation_mm=dev, edge_cuts=cuts, refit_failures=why)
        if cut_note:
            info["edge_cut_note"] = cut_note
        if len(out.Solids) != 1 or not out.isValid():
            info["reason"] = "the finished solid is not one valid solid"
            return solid, info
        out = out.Solids[0]
        again = _adaptive(out)
        now = abs(float(out.Volume) - again) / again
        if abs(again - exact) > VOLUME_SAME * exact:
            info["reason"] = f"the finished solid changed the adaptive volume ({again:.8g} against {exact:.8g})"
        elif now >= 0.5 * gap:
            info["reason"] = f"Shape.Volume did not get at least twice as near ({now:.3e} against {gap:.3e})"
        else:
            info.update(applied=True, shape_volume_mm3=float(out.Volume), shape_volume_gap=now, reason="")
            return out, info
    except Exception as exc:  # noqa: BLE001 - OCCT raises on a failed boolean or fix; the exact solid stays
        info["reason"] = f"{type(exc).__name__}: {exc}"
    finally:
        info["seconds"] = time.perf_counter() - t0
    return solid, info


def plane_walls(solid):
    """BUG-5220: `solid` with each flat B-spline face (a wall ruled between two circles is a flat ring) rebuilt as a
    plane: OCCT rounds and chamfers no edge of a B-spline ring. Unchanged when the rebuilt solid is not the same."""
    _, Part = _foamcad()
    faces, swapped = [], 0
    try:
        for face in solid.Faces:
            if face.Surface.TypeId != "Part::GeomBSplineSurface" or face.findPlane(1e-7) is None:
                faces.append(face)
                continue
            rim = [e for e in face.Edges if not e.isSeam(face)]
            flat = Part.makeFace([Part.Wire(g) for g in Part.sortEdges(rim)], "Part::FaceMakerBullseye").Faces
            if len(flat) != 1 or abs(flat[0].Area - face.Area) > 1e-6 * face.Area:
                return solid
            faces.append(flat[0])
            swapped += 1
        if not swapped:
            return solid
        shell = Part.makeShell(faces)
        shell.sewShape()
        if not has_shell(shell):
            return solid
        made = solid_from_shell(shell)
        if made.Volume < 0:
            made.reverse()
        same = made.isValid() and abs(made.Volume - abs(solid.Volume)) <= 1e-6 * made.Volume
    except Exception:  # noqa: BLE001 - OCCT refuses a face or the sewing: the solid stays as it was
        return solid
    return made if same else solid


def finish_report(solid, report, tolerance):
    """(solid, report) with `finish` applied: the report's `raw_volume_mm3` becomes the solid's own
    `Shape.Volume` and `shape_volume` says what was done. `volume_mm3` is untouched."""
    out, info = finish(solid, tolerance, report.get("volume_mm3"))
    report = dict(report, raw_volume_mm3=info["shape_volume_mm3"], shape_volume=info)
    return plane_walls(out), report
