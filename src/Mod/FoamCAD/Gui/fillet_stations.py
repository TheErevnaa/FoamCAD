# SPDX-License-Identifier: LGPL-2.1-or-later
"""B2 FT-7: what the Fillet panel sends to the facade -- pure (no Qt, no FoamCAD).

The panel's two tables (radius rows, variable-radius stations) keep their data as the text
the old text box took, so the field stays the single source of the request:

- radius rows ``"1,2:3; 4:5.5"``: edge numbers, a colon, a radius in mm, one row per rule;
- stations ``"0.25:8; 0.6:5"``: the fraction of the edge's length, a colon, a radius in mm.

``request`` turns the panel's values and the picks into ``(operation, params)``: a plain
constant radius stays ``CAD.FILLET`` on edges and a plain variable one stays
``CAD.FILLET.VARIABLE`` (their old payloads, unchanged); anything the suite adds goes to
``CAD.FILLET`` with ``rows`` / ``width`` / ``full_round`` / ``method`` / ``propagate``.

E4 (wave E) adds three modes: ``Conic`` (two distances and an optional rho: asymmetric and
conic rounds), ``Face fillet`` (two picked faces that need not share an edge) and ``Hold line``
(an edge picked on another object that the round must touch).
"""

from __future__ import annotations

from foamcad.cad.number_text import list_number
from foamcad.facade import Quantity
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

MODES = ("Constant", "Variable", "Chordal width", "Full round", "Conic", "Face fillet", "Hold line")
METHODS = ("Edge", "Rolling ball")
#: BUG-2542: the radius modes Fillet may remember: complete with numbers alone (no stations, no picks).
REMEMBERED_MODES = ("Constant", "Chordal width", "Conic")
#: The panel fields and tables each radius mode reads (propagate and method belong to all).
MODE_FIELDS = {"Constant": ("radius", "setback"), "Variable": ("radius_start", "radius_end"),
               "Chordal width": ("width",), "Full round": (),
               "Conic": ("distance1", "distance2", "rho"), "Face fillet": ("radius", "rho"),
               "Hold line": ("hold_line",)}
MODE_TABLES = {"Constant": ("rows",), "Variable": ("stations",), "Chordal width": (), "Full round": (),
               "Conic": (), "Face fillet": (), "Hold line": ()}
#: Every mode-dependent field, for the panel's show/hide pass.
ALL_FIELDS = ("radius", "radius_start", "radius_end", "width", "distance1", "distance2", "rho", "hold_line",
              "setback")


def shown_fields(mode: str) -> set:
    """The panel fields on show for `mode`."""
    return set(MODE_FIELDS[mode]) | {"propagate", "method"}


def shown_tables(mode: str) -> tuple:
    return MODE_TABLES[mode]


#: BUG-4629: the canvas chips of a mode's own values, ``(name, title, label, field, at)``. The title is the
#: chip's move grip and the label its value's scrub handle, side by side: the two never read the same (the
#: Constant chip read "Radius Radius").
MODE_CHIPS = {"Constant": (("radius", "Fillet", "Radius", "radius", 0.5),),
              "Chordal width": (("width", "Fillet", "Width", "width", 0.5),),
              "Variable": (("start", "Start", "Radius", "radius_start", 0.0),
                           ("end", "End", "Radius", "radius_end", 1.0))}


# ------------------------------------------------------------------ the two tables as text


def parse_stations(text) -> list:
    """``"at:radius; at:radius"`` as CAD.FILLET.VARIABLE ``stations``; blank gives none."""
    stations = []
    for item in str(text).split(";"):
        if not item.strip():
            continue
        try:
            at, radius = (list_number(part) for part in item.split(":"))
        except ValueError:
            raise ValueError(tr("Stations: write each station as at:radius, e.g. 0.25:8; 0.6:5 "
                             "(got %r)") % item.strip()) from None
        stations.append({"at": at, "radius": Quantity(radius, "mm")})
    return stations


def stations_text(rows) -> str:
    """The text form of table rows ``[(at, radius_mm)]``."""
    return "; ".join("%s:%s" % (_num(at), _num(radius)) for at, radius in rows)


def check_stations(rows) -> None:
    """Raise ValueError (a sentence for the panel) when station rows ``[(at, radius_mm)]`` are not valid."""
    previous = 0.0
    for n, (at, radius) in enumerate(rows, 1):
        if not previous < at < 1.0:
            raise ValueError(tr("Station %d is at %g; stations lie strictly between 0 and 1, in "
                             "increasing order (0 and 1 are the Start and End radii)") % (n, at))
        if not radius > 0.0:
            raise ValueError(tr("Station %d radius must be greater than zero") % n)
        previous = at


def next_station(rows, radius: float):
    """A new station row: halfway from the last one to the end, at the mean radius so far."""
    last = rows[-1][0] if rows else 0.0
    mean = sum(r for _, r in rows) / len(rows) if rows else radius
    return round(last + (1.0 - last) / 2.0, 4), round(mean, 4)


def parse_rows(text) -> list:
    """``"1,2:3; 4:5.5"`` as ``[{"edges": [1, 2], "radius": 3.0}, ...]`` (radius in mm); blank gives none."""
    rows = []
    for item in str(text).split(";"):
        if not item.strip():
            continue
        try:
            edges, radius = item.split(":")
            numbers = [int(part) for part in edges.replace(" ", ",").split(",") if part.strip()]
            value = list_number(radius)
            if not numbers or min(numbers) < 1:
                raise ValueError
        except ValueError:
            raise ValueError(tr("Radius rows: write each row as edges:radius, e.g. 1,2:3; 4:5.5 "
                             "(edge numbers, then the radius in mm; got %r)") % item.strip()) from None
        rows.append({"edges": numbers, "radius": value})
    return rows


def parse_keep(text) -> list:
    """Face numbers from 'Keep features' ('3,4 5' or 'Face3, Face4'); ValueError names a bad item."""
    out = []
    if isinstance(text, (list, tuple)):  # A2-03: the Keep features pick box gives "Obj.FaceN" picks
        text = ",".join(str(ref).rpartition(".")[2] for ref in text)
    for item in str(text or "").replace(";", ",").replace(" ", ",").split(","):
        item = item.strip()
        if not item:
            continue
        digits = item[4:] if item.lower().startswith("face") else item
        if not digits.isdigit() or int(digits) < 1:
            raise ValueError(tr("Keep features: write face numbers like 3,4,5 (got %r)") % item)
        out.append(int(digits))
    return sorted(set(out))


def rows_text(rows) -> str:
    return "; ".join("%s:%s" % (",".join(str(e) for e in row["edges"]), _num(row["radius"])) for row in rows)


def _num(value) -> str:
    return ("%.6f" % float(value)).rstrip("0").rstrip(".") or "0"


# ------------------------------------------------------------------ the request


def request(values, base, edges, faces=()):
    """(operation, params) for the Fillet panel; ValueError says what to pick or type.

    3-B (BUG-2764): a typed Name names the fillet; blank keeps the operation's default."""
    operation, params = _request(values, base, edges, faces)
    name = str(values.get("name") or "").strip()
    if name:
        params["name"] = name
    return operation, params


def _request(values, base, edges, faces=()):
    mode = values.get("radius_mode", "Constant")
    extra = {}
    if values.get("method", "Edge") == "Rolling ball":
        extra["method"] = "rolling_ball"
    if not values.get("propagate", True):
        extra["propagate"] = False
    # BUG-2409: the panel's Vertex setback is a length field, so it arrives as a Quantity in the chosen unit
    setback = values.get("setback") or 0.0
    if not isinstance(setback, Quantity):
        setback = Quantity(float(setback), "mm")
    if setback.value > 0.0 and mode == "Constant":  # BUG-920: fillets stop short of a three-edge corner
        extra["setback"] = setback
    kept = parse_keep(values.get("keep_features", ""))
    if kept:
        extra["keep_features"] = kept
    if mode == "Full round":
        faces = list(faces)
        if not faces:
            raise ValueError(tr("Full round: select the face to round away, then (optionally) the two "
                             "faces beside it"))
        if len(faces) == 2:
            raise ValueError(tr("Full round: select the centre face alone, or the centre face and both "
                             "side faces; two faces leave it unclear which is the centre"))
        full = {"face": faces[0]}
        if len(faces) >= 3:
            full["sides"] = faces[1:3]
        return "CAD.FILLET", dict(base=base, full_round=full, **extra)
    rho = float(values.get("rho") or 0.0)
    if mode == "Face fillet":
        faces = list(faces)
        if len(faces) != 2:
            raise ValueError(tr("Face fillet: select exactly two planar faces of the solid (they need not "
                             "share an edge)"))
        spec = {"faces": faces, "radius": values["radius"]}
        if rho > 0.0:
            spec["rho"] = rho
        return "CAD.FILLET", dict(base=base, face_fillet=spec, **extra)
    if not edges:
        raise ValueError(tr("select the edge(s) to round on the solid"))
    if mode == "Conic":
        params = dict(base=base, edges=edges, distances=[values["distance1"], values["distance2"]], **extra)
        if rho > 0.0:
            params["rho"] = Quantity(rho, "ratio")
        return "CAD.FILLET", params
    if mode == "Hold line":
        line = str(values.get("hold_line") or "").strip()
        if not line:
            raise ValueError(tr("Hold line: pick the curve (or Obj.EdgeN) on the face beside the edge that the "
                             "round must touch"))
        return "CAD.FILLET", dict(base=base, edges=edges, hold_line=line, **extra)
    if mode == "Chordal width":
        return "CAD.FILLET", dict(base=base, edges=edges, width=values["width"], **extra)
    if mode == "Variable":
        stations = parse_stations(values.get("stations", ""))
        if not extra:
            params = dict(base=base, edges=edges, radius_start=values["radius_start"],
                          radius_end=values["radius_end"])
            if stations:
                params["stations"] = stations
            return "CAD.FILLET.VARIABLE", params
        row = {"edges": edges, "radius_start": values["radius_start"], "radius_end": values["radius_end"]}
        if stations:
            row["stations"] = stations
        return "CAD.FILLET", dict(base=base, rows=[row], **extra)
    rows = parse_rows(values.get("radius_rows", ""))
    if not rows:
        return "CAD.FILLET", dict(base=base, edges=edges, radius=values["radius"], **extra)
    listed = {e for row in rows for e in row["edges"]}
    out = [{"edges": row["edges"], "radius": Quantity(row["radius"], "mm")} for row in rows]
    rest = [e for e in edges if e not in listed]
    if rest:  # the picked edges no row names take the Radius field
        out.append({"edges": rest, "radius": values["radius"]})
    return "CAD.FILLET", dict(base=base, rows=out, **extra)


# ------------------------------------------------------------------ Round Edge (Pull on edges)

#: 3-B (BUG-2764): the round types Round Edge offers (the Fillet modes an edge pick can take alone).
EDGE_ROUND_MODES = ("Constant", "Chordal width", "Conic", "Hold line")
#: The Round Edge option fields each round type reads (Radius is the Pull card's own distance field).
EDGE_ROUND_FIELDS = {"Constant": ("setback", "radius_rows"), "Chordal width": ("width",),
                     "Conic": ("distance1", "distance2", "rho"), "Hold line": ("hold_line",)}
EDGE_ROUND_ALL = ("width", "distance1", "distance2", "rho", "hold_line", "setback", "radius_rows")


def edge_round_request(values, base, edges):
    """3-B (BUG-2764): (operation, params) for Pull on edges (Round Edge): DIRECT.PULL.EDGE_ROUND with every
    Fillet option an edge pick can take, or CAD.CHAMFER; a plain round keeps its old payload
    {base, edges, distance}. ValueError says what to pick or type."""
    name = str(values.get("name") or "").strip()
    if values.get("mode") == "Chamfer":
        params = {"base": base, "edges": edges, "distance": values["distance"]}
        if name:
            params["name"] = name
        return "CAD.CHAMFER", params
    if not edges:
        raise ValueError(tr("Edge round requires selected edges"))
    _operation, params = request(dict(values, radius=values["distance"],
                                      radius_mode=values.get("radius_mode", "Constant")), base, edges)
    if set(params) == {"base", "edges", "radius"}:
        return "DIRECT.PULL.EDGE_ROUND", {"base": base, "edges": edges, "distance": values["distance"]}
    return "DIRECT.PULL.EDGE_ROUND", params
