# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fluid and auxiliary domain creation (Master Plan FC6, §11).

Turning a solid model into the volume the fluid occupies: enclosures, boolean
subtraction, and the auxiliary regions a case needs around them.

Split the way `prep` is. `domain.py` is pure arithmetic -- where the walls go --
and `handlers.py` is the adapter that turns those numbers into solids. The
split is not tidiness: an enclosure sized wrongly produces geometry that is
perfectly valid and physically meaningless, so the sizing must be checkable
without a kernel.

**What is here is FC6's external-aerodynamic path, not FC6.** Internal volume
extraction is gated by RG4, which is open (Plan/artifacts/06); rotating, porous,
CHT and baffle regions are unimplemented. Unregistered operations report as
unavailable, which is the honest failure mode -- §3.10 forbids presenting
uncertified capability as certified, and a stub returning something plausible is
how that gets broken.

Two `post_v1` rows are registered alongside the V1 ones and held to the same
bar: `CFD.ENCLOSURE.CUSTOM` and `CFD.OVERSET_REGION`, each with closed-form
corpus evidence and a section in `Test/cfd_corpus_check.py`. Their sizing lives
in `domain.py` with everything else's, for the same reason -- a custom
enclosure that does not contain the model, and an overset region that overlaps
nothing, are both mistakes a kernel builds without complaint.
"""

from .domain import (
    Bounds,
    CustomEnclosure,
    Cylinder,
    DomainError,
    Margins,
    Overset,
    Sphere,
    box_enclosure,
    box_overlap,
    custom_enclosure,
    cylinder_enclosure,
    overset_bounds,
    padded_box,
    parse_axis,
    sphere_enclosure,
)
from .handlers import (
    CONTAINMENT_TOL_REL,
    HANDLERS,
    PROVENANCE_TOL_MM,
    register_all,
)

__all__ = [
    "CONTAINMENT_TOL_REL",
    "HANDLERS",
    "PROVENANCE_TOL_MM",
    "Bounds",
    "CustomEnclosure",
    "Cylinder",
    "DomainError",
    "Margins",
    "Overset",
    "Sphere",
    "box_enclosure",
    "box_overlap",
    "custom_enclosure",
    "cylinder_enclosure",
    "overset_bounds",
    "padded_box",
    "parse_axis",
    "register_all",
    "sphere_enclosure",
]
