# SPDX-License-Identifier: LGPL-2.1-or-later
"""B1: what the solid-feature option panels mean as facade parameters.

Pure functions (no Qt, no FoamCAD): the panel values and the picked names go in, the parameter dictionary of
``CAD.RIB`` / ``CAD.SCALE`` / ``CAD.THREAD`` / ``CAD.DOME`` / ``CAD.SPLIT_LINE`` / ``CAD.WRAP`` /
``CAD.BOUNDARY.BOSS`` comes out. A blank advanced field keeps the handler's default; a value the panel cannot
turn into a parameter raises ``ValueError`` with the field named.
"""

from __future__ import annotations
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def _number_list(text, count, label):
    from foamcad.cad.number_text import read_list  # noqa: PLC0415

    try:
        numbers = read_list(str(text), count)
    except ValueError:
        raise ValueError(tr("%s: write numbers separated by commas (got %r)") % (label, str(text))) from None
    if len(numbers) != count:
        raise ValueError(tr(
                "%s: give %d numbers, e.g. %s (got %d)") % (label, count, ", ".join(["1"] * count), len(numbers)))
    return numbers


def _names(text):
    if isinstance(text, (list, tuple)):  # A2-03: a pick box gives the picked names
        return [str(part).strip() for part in text if str(part).strip()]
    return [part.strip() for part in str(text).replace(";", ",").split(",") if part.strip()]


def _field_error(name, text):
    """A1-13 / A2-30: a refusal about one field, shown beside it (2B ``options_host.FieldError``)."""
    try:
        from .options_host import FieldError  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat path
        from options_host import FieldError  # type: ignore
    return FieldError(name, text)


def picked(value, label, field=None):
    """A2-03: the one name in a pick box (a face pick keeps its "Obj.FaceN"); ValueError names the empty box,
    a FieldError on ``field`` when given (A1-13: the text shows beside the box)."""
    name = str(value or "").strip()
    if not name:
        if field:
            raise _field_error(field, tr("%s: pick it in the view") % label)
        raise ValueError(tr("%s: pick it in the view") % label)
    return name


def _named(params, values):
    if str(values.get("name", "")).strip():
        params["name"] = str(values["name"]).strip()
    return params


def _positive(value, label):
    if float(getattr(value, "value", value)) <= 0.0:
        raise ValueError(tr("%s must be greater than zero") % label)
    return value


def rib_params(values, base, profile):
    params = {"base": base, "profile": profile, "thickness": _positive(values["thickness"], tr("Thickness")),
              "direction": str(values["direction"]).lower(), "side": str(values["side"]).lower()}
    draft = values.get("draft")
    if draft is not None and abs(float(getattr(draft, "value", draft))) > 1e-12:
        params["draft"] = draft
    if not values.get("extend", True):
        params["extend"] = False
    if values.get("flip"):
        params["flip"] = True
    return _named(params, values)


def scale_params(values, targets):
    if not targets:
        raise ValueError(tr("Scale: select the body or bodies to scale"))
    params = {"target": list(targets)}
    if str(values.get("factors", "")).strip():
        params["factors"] = _number_list(values["factors"], 3, tr("Factors"))
        if min(params["factors"]) <= 0.0:
            raise ValueError(tr("Factors must all be greater than zero (use Mirror to flip a body)"))
    else:
        params["factor"] = float(values["factor"])
        if params["factor"] <= 0.0:
            raise ValueError(tr("Factor must be greater than zero (use Mirror to flip a body)"))
    params["about"] = scale_about(values)
    if values.get("copy"):
        params["copy"] = True
    return _named(params, values)


#: D18 (SolidWorks parity): the Scale panel's "Scale about" choices; Centroid is the default.
SCALE_ABOUT = ("Centroid", "Bounding box centre", "Origin", "Coordinate system", "Anchor point")


def scale_about(values):
    """D18: CAD.SCALE ``about`` for the panel's Scale about choice, always explicit (MCP's default stays origin)."""
    choice = str(values.get("about") or SCALE_ABOUT[0])
    if choice == "Centroid":
        return "centre_of_mass"  # i18n-ok: CAD.SCALE about value
    if choice == "Bounding box centre":  # BUG-4789
        return "bounding_box_centre"  # i18n-ok: CAD.SCALE about value
    if choice == "Origin":
        return "origin"  # i18n-ok: CAD.SCALE about value
    if choice == "Coordinate system":
        return picked(values.get("frame"), tr("Coordinate system"), "frame").partition(".")[0]
    if choice == "Anchor point":
        point = values.get("anchor")
        if isinstance(point, str):
            return picked(point, tr("Anchor point"), "anchor")
        if point is None or len(point) != 3:
            raise _field_error("anchor", tr("Anchor point: pick a vertex or a point, or type x, y, z"))
        from foamcad.facade.envelope import Quantity  # noqa: PLC0415
        # BUG-4074: CAD.SCALE reads each coordinate with to_mm, which refuses a bare float
        return [c if isinstance(c, Quantity) else Quantity(float(getattr(c, "value", c)), "mm") for c in point]
    raise ValueError(tr("Scale about: unknown choice %r") % choice)


def thread_params(values, face):
    params = {"face": face, "hand": str(values["hand"]).lower(), "from_end": str(values["from_end"]).lower()}
    if str(values.get("size", "")).strip():
        params["size"] = str(values["size"]).strip()
    for key in ("pitch", "length", "runout"):
        quantity = values.get(key)
        if quantity is not None and float(getattr(quantity, "value", quantity)) > 0.0:
            params[key] = quantity
    if str(values.get("tolerance_class", "")).strip():
        params["tolerance_class"] = str(values["tolerance_class"]).strip()
    if values.get("cosmetic"):
        params["cosmetic"] = True
    return _named(params, values)


def dome_params(values, face):
    params = {"face": face, "height": _positive(values["height"], tr("Height"))}
    for key in ("elliptical", "continuous", "reverse"):
        if values.get(key):
            params[key] = True
    return _named(params, values)


def split_params(values, target, tool=None, faces=()):
    mode = str(values["mode"]).lower()
    params = {"target": target, "mode": mode}
    if mode == "project":
        if not tool:
            raise ValueError(tr("Split Line: also select the sketch or curve to project"))
        params["tool"] = tool
        if values.get("through"):
            params["through"] = True
    elif mode == "intersect":
        plane = str(values.get("plane", "Picked face or body"))
        if plane in ("XY", "XZ", "YZ"):
            params["plane"] = plane
            params["offset"] = values["offset"]
        elif tool:
            params["tool"] = tool
        else:
            raise ValueError(tr("Split Line: pick a face or body to cut with, or choose the XY, XZ or YZ plane"))
    direction = str(values.get("direction", "")).strip()
    if direction and mode != "intersect":
        params["direction"] = _number_list(direction, 3, tr("Direction")) if "," in direction else direction.upper()
    if faces:
        params["faces"] = list(faces)
    return _named(params, values)


def wrap_params(values, face, sketch):
    mode = str(values["mode"]).lower()
    params = {"face": face, "sketch": sketch, "mode": mode}
    if mode != "scribe":
        params["depth"] = _positive(values["depth"], tr("Depth"))
    angle = values.get("angle")
    if angle is not None and abs(float(getattr(angle, "value", angle))) > 1e-12:
        params["angle"] = angle
    return _named(params, values)


def boundary_params(values, sections, target=""):
    mode = str(values["mode"]).lower()
    result = str(values["result"]).lower()
    params = {"mode": mode, "result": result}
    if mode == "sections":
        if len(sections) < 2:
            raise ValueError(tr("Boundary Boss: select two or more closed section sketches, in order"))
        params["sections"] = list(sections)
        if values.get("ruled"):
            params["ruled"] = True
    else:
        if not sections:
            raise ValueError(tr("Boundary Boss: select the closed boundary loops, one per face"))
        params["boundaries"] = list(sections)
    if result != "base":
        target = str(values.get("target", "") or target).strip()
        if not target:
            raise ValueError(tr(
                    "Boundary Boss: name the solid to %s into") % (tr("fuse") if result == "boss" else tr("cut")))
        params["target"] = target
    guides = _names(values.get("guides", ""))
    if guides:
        params["guides"] = guides
    tolerance = values.get("guide_tolerance")
    if tolerance is not None and float(getattr(tolerance, "value", tolerance)) > 0.0 and guides:
        params["guide_tolerance"] = tolerance
    return _named(params, values)
