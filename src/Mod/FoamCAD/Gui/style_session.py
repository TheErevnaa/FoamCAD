# SPDX-License-Identifier: LGPL-2.1-or-later
"""SF-1: the style-spline editor's panel logic and canvas session.

The pure part (above ``StyleSession``) decides what the Style Spline panel's values mean as
``CAD.CURVE.STYLE`` parameters and how an end handle drags; ``StyleSession`` is the pole editor's
canvas session (CV polygon, press/drag/Esc) with two more drag modes and a live curvature comb:

- **Tangent**: dragging pole 2 (or the last-but-one pole) moves it along the end tangent only;
- **Curvature**: dragging pole 3 (or the last-but-two) moves it along the end's osculating normal,
  which is how the end curvature changes (``k = (p-1)/p * h / a^2``);
- the comb (teeth away from the centre of curvature, scaled by the panel's comb scale) is drawn from
  the displayed poles on every change, so it moves while a handle is dragged.

Nothing is edited until Done: the panel's preview runs the facade op on every change and Done sends one
call, so a session is one undo step. Esc or Cancel drops it.
"""

from __future__ import annotations

from foamcad.cad.number_text import read_list
from . import pole_editor as pe
from . import surface_params as sp
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

#: The panel's Action choice -> the op's action.
STYLE_LABELS = {"Move poles": "move_poles", "End tangent": "end_tangent", "End curvature": "end_curvature",
                "Degree": "degree", "Match to edge": "match", "Unlink end": "unlink"}
#: The panel fields each action reads (the rest are hidden).
STYLE_FIELDS = {
    "move_poles": ("mode", "poles", "dx", "dy", "dz", "preserve_start", "preserve_end"),
    "end_tangent": ("end", "tangent_length", "tangent_dir"),
    "end_curvature": ("end", "curvature", "normal"),
    "degree": ("degree", "tolerance"),
    "match": ("end", "edge", "edge_end", "continuity", "tension_length", "linked"),
    "unlink": ("end",),
}
#: How a drag moves the picked poles: the pole editor's modes plus the two end-handle modes.
DRAG_MODES = ("View plane", "X", "Y", "Z", "Tangent", "Curvature")
EDGE_ENDS = ("Nearest", "start", "end")
COMB_TEETH = 60
COMB_COLOUR = (0.85, 0.15, 0.75)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def xyz(text, what):
    """'1, 2, 3' -> (1.0, 2.0, 3.0); blank -> None."""
    text = str(text).strip()
    if not text:
        return None
    try:
        parts = read_list(text, 3)
    except ValueError:
        raise ValueError(tr("{what}: three numbers x, y, z, e.g. 0, 1, 0").format(what=what)) from None
    if len(parts) != 3:
        raise ValueError(tr("{what}: three numbers x, y, z, e.g. 0, 1, 0").format(what=what))
    return tuple(parts)


def handle_axis(poles, degree, key, mode):
    """The unit direction a *mode* drag of pole *key* moves it along, or (None, why).

    *poles* is the list of poles before the drag. Tangent: pole 2 / last-but-one, along the end tangent;
    Curvature: pole 3 / last-but-two, along the end's osculating normal.
    """
    from foamcad.cad import style_spline as ss  # noqa: PLC0415

    n = len(poles)
    i = key[0]
    if mode == "Tangent":
        ends = {n - 1: "end", 2: "start"}
    else:
        # with 5 poles pole 3 is both ends' handle; the start takes it (the panel sets the end)
        ends = {n - 2: "end", 3: "start"}
    end = ends.get(i)
    if end is None or n < 3:
        want = "pole 2 or %d" % (n - 1) if mode == "Tangent" else "pole 3 or %d" % (n - 2)
        return None, f"{mode} drags {want}; pole {i} is not a handle"
    try:
        info = ss.end_info(poles, degree, end)
    except Exception as exc:  # noqa: BLE001 - shown in the status line
        return None, str(exc)
    if mode == "Tangent":
        return info["tangent"], None
    if info["normal"] is None:
        return None, f"the {end} is straight: type a Normal and a Curvature in the panel to curve it"
    return info["normal"], None


def style_payload(target, values, moves=None):
    """CAD.CURVE.STYLE parameters from the panel (and the canvas session's *moves*)."""
    action = STYLE_LABELS[values["action"]]
    payload = {"target": target, "action": action,
               "comb_samples": int(values.get("comb_samples", 40))}
    if float(values.get("comb_scale", 0.0) or 0.0) > 0.0:
        payload["comb_scale"] = float(values["comb_scale"])
    if action == "move_poles":
        if moves is not None:
            payload["moves"] = sp._mm_moves(moves)
        else:
            poles = sp.numbers(values["poles"], tr("Poles"))
            if not poles or any(p != int(p) or p < 1 for p in poles):
                raise ValueError(tr("Poles lists 1-based pole numbers, e.g. 2, 3"))
            payload["poles"] = [int(p) for p in poles]
            payload["delta"] = [values["dx"], values["dy"], values["dz"]]
        ends = [values["preserve_start"], values["preserve_end"]]
        if ends != ["none", "none"]:
            payload["preserve"] = ends
        return payload
    payload["end"] = values["end"]
    if action == "end_tangent":
        length = float(values["tangent_length"])
        direction = xyz(values["tangent_dir"], tr("Direction"))
        if length <= 0.0 and direction is None:
            raise ValueError(tr("End tangent: type a length, a direction, or both"))
        if length > 0.0:
            payload["length"] = sp.mm(length)
        if direction is not None:
            payload["direction"] = list(direction)
    elif action == "end_curvature":
        payload["curvature"] = float(values["curvature"])
        normal = xyz(values["normal"], tr("Normal"))
        if normal is not None:
            payload["normal"] = list(normal)
    elif action == "unlink":
        pass
    elif action == "degree":
        payload.pop("end")
        payload["degree"] = int(values["degree"])
        payload["tolerance"] = sp.mm(float(values["tolerance"]))
        payload["hold"] = values.get("hold", "G1")
    else:
        edge = str(values["edge"]).strip()
        if not edge:
            raise ValueError(tr("Match to edge: pick an edge with the spline (Ctrl-click it), or type 'Object.EdgeN'"))
        payload["edge"] = edge
        payload["continuity"] = values["continuity"]
        if values["edge_end"] != EDGE_ENDS[0]:
            payload["edge_end"] = values["edge_end"]
        if float(values["tension_length"]) > 0.0:
            payload["length"] = sp.mm(float(values["tension_length"]))
        if values.get("linked"):
            payload["linked"] = True
    return payload


# --------------------------------------------------------------------- GUI


class StyleSession(pe.PoleSession):  # pragma: no cover - GUI
    """The pole editor's session with end-handle drag modes and a live curvature comb."""

    comb_on = True
    comb_factor = 0.0  # 0: automatic scale
    degree = 3
    knots = ()
    mults = ()
    preview_comb = None

    def configure(self, degree, knots, mults):
        self.degree, self.knots, self.mults = int(degree), list(knots), list(mults)
        self.draw()

    # ------------------------------------------------------------ comb

    def set_comb(self, on, factor):
        self.comb_on, self.comb_factor = bool(on), float(factor)
        self.draw()

    preview_polygon = None

    def set_preview_comb(self, samples, polygon=None):
        """The comb and control polygon of the last preview (used while the poles are not the thing being edited)."""
        self.preview_comb, self.preview_polygon = samples, polygon
        if not self.enabled:
            self.draw()

    def _draw_polygon(self, points):
        """M7 D-B042-5: the previewed control polygon, drawn but not draggable (End tangent, Degree...)."""
        coin = self.coin
        node = coin.SoSeparator()
        material = coin.SoMaterial()
        material.diffuseColor = (0.25, 0.35, 0.85)
        coordinate = coin.SoCoordinate3()
        coordinate.point.setValues(0, len(points), points)
        line_set = coin.SoLineSet()
        line_set.numVertices.setValue(len(points))
        markers = coin.SoMarkerSet()
        markers.markerIndex = coin.SoMarkerSet.CIRCLE_FILLED_7_7
        for child in (material, coordinate, line_set, markers):
            node.addChild(child)
        self.layers.addChild(node)

    def _local_comb(self):
        from foamcad.cad import style_spline as ss  # noqa: PLC0415

        poles = self.displayed()
        return ss.comb_from_poles([poles[k] for k in sorted(poles)], self.degree, self.knots, self.mults,
                                  COMB_TEETH, self.comb_factor if self.comb_factor > 0.0 else None)

    def draw(self):
        super().draw()
        if not self.enabled and self.preview_polygon:
            self._draw_polygon([tuple(p) for p in self.preview_polygon])
        if not self.comb_on or not self.knots:
            return
        try:
            if self.enabled:
                points, tips = self._local_comb()
            elif self.preview_comb:
                points = [tuple(s["point"]) for s in self.preview_comb]
                tips = [tuple(s["tip"]) for s in self.preview_comb]
            else:
                return
        except Exception as exc:  # noqa: BLE001 - the comb is a display; the edit does not depend on it
            self.status(f"curvature comb: {kernel_words(exc)}")
            return
        coin = self.coin
        node = coin.SoSeparator()
        material = coin.SoMaterial()
        material.diffuseColor = COMB_COLOUR
        style = coin.SoDrawStyle()
        style.lineWidth = 1.0
        coords, counts = [], []
        for p, t in zip(points, tips):
            coords += [p, t]
            counts.append(2)
        coords += tips
        counts.append(len(tips))
        coordinate = coin.SoCoordinate3()
        coordinate.point.setValues(0, len(coords), coords)
        lines = coin.SoLineSet()
        lines.numVertices.setValues(0, len(counts), counts)
        for child in (material, style, coordinate, lines):
            node.addChild(child)
        self.layers.addChild(node)
        self.comb_points = len(points)

    # ------------------------------------------------------------ drag

    def move(self, pixel):
        if self.drag is None or self.mode not in ("Tangent", "Curvature"):
            return super().move(pixel)
        here = self._focal(pixel)
        raw = tuple(b - a for a, b in zip(self.drag[1], here))
        base = [self.base[k] for k in sorted(self.base)]
        deltas = {}
        for key in self.selected:
            axis, why = handle_axis(base, self.degree, key, self.mode)
            if axis is None:
                self.status(why)
                continue
            k = _dot(raw, axis)
            deltas[key] = tuple(k * c for c in axis)
        self.drag = (self.drag[0], self.drag[1], deltas)
        self.draw()
        self.on_change()
        return True


__all__ = ["COMB_TEETH", "DRAG_MODES", "EDGE_ENDS", "STYLE_FIELDS", "STYLE_LABELS", "StyleSession", "handle_axis",
           "style_payload", "xyz"]
