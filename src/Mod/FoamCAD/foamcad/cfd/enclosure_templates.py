# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-6: far-field enclosure templates, sized as multiples of the model's flow length.

Pure geometry arithmetic, no FoamCAD.  A template is a set of clearances written as multiples of
the flow length L (the model's extent along the flow axis), which is how an analyst states a domain
("5 L upstream, 10 L downstream") and how the numbers scale when the model does.  The multiples are
starting points, disclosed in the enclosure artifact; they are not a validated domain-size rule and
nothing here judges whether a wake has room to develop.
"""

from __future__ import annotations

from .domain import parse_axis

#: Clearance multiples of the flow length L, by template.  `bottom` of the ground template is 0: the
#: floor of the box is the ground plane, so the model sits on it.
TEMPLATES: dict[str, dict[str, float]] = {
    "external": {"upstream": 5.0, "downstream": 10.0, "side": 5.0, "top": 5.0, "bottom": 5.0},
    "wind_tunnel": {"upstream": 2.0, "downstream": 5.0, "side": 1.5, "top": 1.5, "bottom": 1.5},
    "ground": {"upstream": 5.0, "downstream": 10.0, "side": 5.0, "top": 5.0, "bottom": 0.0},
}
NAMES = tuple(TEMPLATES)
MARGIN_KEYS = ("upstream", "downstream", "side", "top", "bottom")


def flow_length(minimum, maximum, flow_axis: str = "+x") -> float:
    """The model's extent along the flow axis, mm.  A zero extent (a flat baffle across the flow) is
    refused: every multiple of it would be zero and the enclosure flat."""
    index, _ = parse_axis(flow_axis)
    length = float(maximum[index]) - float(minimum[index])
    if length <= 0.0:
        raise ValueError(
            "the model has no extent along the flow axis %s, so a flow-length multiple is zero; "
            "give explicit margins instead" % flow_axis
        )
    return length


def margins_for(template: str, length_mm: float) -> dict[str, float]:
    """The template's clearances in mm for a flow length `length_mm`."""
    key = str(template).strip().lower().replace(" ", "_").replace("-", "_")
    if key not in TEMPLATES:
        raise ValueError("unknown enclosure template %r; use one of %s" % (template, ", ".join(NAMES)))
    return {name: multiple * length_mm for name, multiple in TEMPLATES[key].items()}
