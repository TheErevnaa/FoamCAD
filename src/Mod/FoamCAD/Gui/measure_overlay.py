# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A4-04: Measure draws what it measured in the 3D view.

A dimension line between the closest points (or between the centres of two
circular picks) with its value written at the middle, as SolidWorks' and
SpaceClaim's Measure do. View only: nothing here touches the model, the
nodes are unpickable (they never block picking or the drawing), and they go
away with the Measure panel or the next reading.

`label_lines` is pure and tested; `show` / `clear` need a GUI session.
"""

from __future__ import annotations

CHANNEL = "measure"
#: The dimension colour: the stock "selection" yellow reads on light and dark backgrounds.
RGB = (1.0, 0.8, 0.0)


def label_lines(reading, quantity) -> tuple:
    """(segment, text) to draw for a reading, or ().

    *segment* is a pair of (x, y, z) points (equal points: a label alone); *quantity(value, dimension)* formats a
    value. The closest points carry the minimum distance; two circular picks also get their centre line, which
    is the number shown first for them. BUG-3837: two labels that would sit on each other are written as one;
    a pair's angle (when not parallel) is written at the first closest point; one pick writes its radius,
    length, area or volume at its centre.
    """
    if reading.get("kind") == "many" and "about_points_mm" in reading:
        # BUG-3651: a line from the centre to each hole, the angle written on the first
        first, second, centre = (tuple(p) for p in reading["about_points_mm"])
        return (((centre, first), "%.4g°" % reading["angle_about_deg"]), ((centre, second), ""))
    if reading.get("kind") == "one":
        return _one_label(reading, quantity)
    if reading.get("kind") != "pair":
        return ()
    out = []
    if "closest_points_mm" in reading and reading.get("min_distance_mm", 0.0) > 0.0:
        p, q = reading["closest_points_mm"]
        out.append(((tuple(p), tuple(q)), quantity(reading["min_distance_mm"])))
    if reading.get("centres") and "centre_points_mm" in reading:
        p, q = reading["centre_points_mm"]
        line = ((tuple(p), tuple(q)), "centres " + quantity(reading["centre_distance_mm"]))
        if out and _same_place(out[0][0], line[0]):
            out[0] = (out[0][0], out[0][1] + "  " + line[1])  # BUG-3837: one label, not two overlapping
            line = (line[0], "")
        out.append(line)
    angle = reading.get("angle_deg")
    if angle is not None and angle > ANGLE_LABEL_MIN_DEG:
        at = next((tuple(p) for p in (reading.get("closest_points_mm") or ())[:1]), None)
        if at is None and "centre_points_mm" in reading:
            at = _middle(*reading["centre_points_mm"])
        if at is not None:
            out.append(((at, at), "%.2f°" % angle))
    return tuple(out)


#: BUG-3837: a pair closer to parallel than this has no angle label (its distance says it all).
ANGLE_LABEL_MIN_DEG = 1e-4


def _middle(p, q):
    return tuple((a + b) / 2.0 for a, b in zip(p, q))


def _same_place(first, second) -> bool:
    """Whether two segments' labels (written at their middles) would overlap."""
    size = max(sum((a - b) ** 2 for a, b in zip(*first)) ** 0.5, sum((a - b) ** 2 for a, b in zip(*second)) ** 0.5)
    gap = sum((a - b) ** 2 for a, b in zip(_middle(*first), _middle(*second))) ** 0.5
    return gap <= 0.05 * size + 1e-9


def _one_label(reading, quantity):
    at = reading.get("at_mm")
    if at is None:
        return ()
    at = tuple(at)
    if "radius_mm" in reading:
        text = "R " + quantity(reading["radius_mm"])
    elif "length_mm" in reading:
        text = quantity(reading["length_mm"])
    elif "volume_mm3" in reading:
        text = quantity(reading["volume_mm3"], "volume")
    elif "area_mm2" in reading:
        text = quantity(reading["area_mm2"], "area")
    else:
        return ()
    return (((at, at), text),)


def clear(document_name):  # pragma: no cover - GUI
    try:
        from .analysis_overlay import clear as clear_channel  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat import path
        from analysis_overlay import clear as clear_channel  # type: ignore[no-redef]  # noqa: PLC0415
    return clear_channel(document_name, CHANNEL)


def show(document_name, segments) -> bool:  # pragma: no cover - GUI
    """Draw *segments* ((p, q), text) in the document's active view; replaces the last drawing."""
    try:
        from . import analysis_overlay as overlay  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat import path
        import analysis_overlay as overlay  # type: ignore[no-redef]  # noqa: PLC0415
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415
    from pivy import coin  # noqa: PLC0415

    overlay.clear(document_name, CHANNEL)
    gui = FoamGui.getDocument(document_name)
    view = getattr(gui, "ActiveView", None) if gui is not None else None
    if not segments or view is None or not hasattr(view, "getSceneGraph"):
        return False
    root = view.getSceneGraph()
    drawing = overlay.start(document_name, CHANNEL)
    points = [FoamApp.Vector(*point) for (p, q), _text in segments for point in (p, q)]
    drawing._lines(root, points, [2] * len(segments), RGB, 2.0)
    for (p, q), text in segments:
        node = coin.SoAnnotation()
        node.setName("FoamCADMeasureLabel")
        style = coin.SoPickStyle()
        style.style = coin.SoPickStyle.UNPICKABLE
        colour = coin.SoBaseColor()
        colour.rgb = coin.SbColor(*RGB)
        place = coin.SoTranslation()
        place.translation = coin.SbVec3f(*[(a + b) / 2.0 for a, b in zip(p, q)])
        label = coin.SoText2()
        label.string = text
        for child in (style, colour, place, label):
            node.addChild(child)
        root.addChild(node)
        drawing._nodes.append((overlay._ds.hold(root), node))  # BUG-1761: `remove` releases every parent it lists
    return True


__all__ = ["CHANNEL", "RGB", "clear", "label_lines", "show"]
