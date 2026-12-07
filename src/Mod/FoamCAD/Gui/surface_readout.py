# SPDX-License-Identifier: LGPL-2.1-or-later
"""D5 (R2-B4, R2-C2, R2-B10, R2-B17): viewport read-outs of the surface tools -- a curvature comb on a
blend or a matched seam, the stations of a continuity check, and the free edges a Sew would join.

The line sets are built by pure functions (testable without a view) from the artifact payloads the facade
ops return; ``show`` draws them through ``analysis_overlay`` under a channel and ``clear`` removes them.
A view effect only: nothing in the document changes and the lines are unpickable.
"""

from __future__ import annotations

try:
    from . import analysis_overlay as overlay
except ImportError:  # pragma: no cover - FoamCAD flat import path
    import analysis_overlay as overlay  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

CHANNEL_COMB = "surface_comb"
CHANNEL_SEAM = "surface_seam"
CHANNEL_CONTINUITY = "surface_continuity"
CHANNEL_FREE = "surface_free_edges"
CHANNEL_TRIM = "surface_trim_cuts"  # BUG-3899: where Trim cuts, live with the preview

COMB_RGB = (0.85, 0.0, 0.85)
GOOD_RGB = (0.1, 0.7, 0.2)
BAD_RGB = (0.9, 0.1, 0.1)
FREE_RGB = (1.0, 0.55, 0.0)
CUT_RGB = (0.0, 0.75, 0.95)


def comb_lines(samples):
    """Polylines for a comb: one tooth (point -> tip) per sample, then the tip chain."""
    lines, tips = [], []
    for sample in samples or ():
        point, tip = tuple(sample["point"]), tuple(sample["tip"])
        lines.append([point, tip])
        tips.append(tip)
    if len(tips) > 1:
        lines.append(tips)
    return lines


def station_lines(detail, g0_tol, g1_tol):
    """(good, bad): a short tick per continuity station, split by the G0 gap / G1 angle limits."""
    good, bad = [], []
    for row in detail or ():
        point = tuple(row["point"])
        failed = (row.get("g0_mm") or 0.0) > g0_tol or (row.get("g1_deg") or 0.0) > g1_tol
        (bad if failed else good).append(point)
    return good, bad


def trim_cut_lines(result):
    """BUG-3899: the cut polylines of a Trim preview's trim_report ([] when there is none)."""
    art = next((a for a in getattr(result, "artifacts", ()) or () if a.kind == "trim_report"), None)
    lines = (art.payload.get("cut_lines") or []) if art is not None else []
    return [[tuple(p) for p in line] for line in lines if len(line) >= 2]


def free_edge_lines(report):
    """Polylines of the free (and non-manifold) edges a Sew report located."""
    out = []
    for key in ("free_edges", "non_manifold"):
        for entry in report.get(key) or ():
            line = [tuple(p) for p in entry.get("polyline") or ()]
            if len(line) >= 2:
                out.append(line)
    return out


def match_text(report):
    """One line: what a Match achieved at the seam, with the measured gap and tangent angle."""
    after = report.get("after") or report
    parts = [tr("achieved %s") % after.get("achieved", "?")]
    if after.get("max_gap_mm") is not None:
        parts.append(tr("gap %.4g mm") % after["max_gap_mm"])
    if after.get("max_angle_deg") is not None:
        parts.append(tr("angle %.4g deg") % after["max_angle_deg"])
    if report.get("seam_comb") is None and report.get("seam_comb_note"):
        parts.append(tr("no comb: {note}").format(note=report["seam_comb_note"]))
    return ", ".join(parts)


def budget_text(seconds, budget):
    """'Preview took 2.1 s of the 30 s budget' (with a warning past 70 percent of it)."""
    text = tr("Preview took %.1f s of the %g s budget") % (seconds, budget)
    return tr("{text}; thin the surface or raise the tolerance").format(text=text) if seconds > 0.7 * budget else text


def _vec():
    import FoamApp  # noqa: PLC0415

    return FoamApp.Vector


def show(document_name, channel, lines, rgb, width=2.0):
    """Draw *lines* (lists of (x, y, z)) in the document's active view; False when there is no view."""
    clear(document_name, channel)
    if not lines:
        return False
    import FoamGui  # noqa: PLC0415

    gui = FoamGui.getDocument(document_name)
    view = getattr(gui, "ActiveView", None) if gui is not None else None
    if view is None or not hasattr(view, "getSceneGraph"):
        return False
    V = _vec()
    points, counts = [], []
    for line in lines:
        points.extend(V(*p) for p in line)
        counts.append(len(line))
    ov = overlay.start(document_name, channel)
    ov._lines(view.getSceneGraph(), points, counts, rgb, width)
    return True


def show_points(document_name, channel, points, rgb, size=3):
    """Short axis ticks at *points*, drawn as little crosses."""
    lines = []
    for x, y, z in points:
        lines.append([(x - size, y, z), (x + size, y, z)])
        lines.append([(x, y - size, z), (x, y + size, z)])
        lines.append([(x, y, z - size), (x, y, z + size)])
    return show(document_name, channel, lines, rgb, 2.0)


def clear(document_name, channel=None):
    return overlay.clear(document_name, channel)


def clear_all(document_name):
    for channel in (CHANNEL_COMB, CHANNEL_SEAM, CHANNEL_CONTINUITY, CHANNEL_FREE, CHANNEL_TRIM):
        overlay.clear(document_name, channel)
