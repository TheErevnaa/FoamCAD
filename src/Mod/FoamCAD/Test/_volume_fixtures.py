# SPDX-License-Identifier: LGPL-2.1-or-later
"""Closed-form volumes for the Q10-lite internal manifold (G1, CF-4 / CR-12).

The fixture is a block with a spherical plenum of radius R at its centre and
cylindrical ports of radius r running from the plenum centre outward. A port's
cylinder is partly inside the sphere (already counted by the sphere), so the
fluid volume is the sphere plus, per port, the part of the cylinder outside it:

    V_port = integral over rho in [0, r] of 2*pi*rho * (L - sqrt(R^2 - rho^2)) drho
           = pi*r^2*L - (2*pi/3) * (R^3 - (R^2 - r^2)^(3/2))

with L the port length measured from the plenum centre to the end of the port.
The numbers come from calculus, not from the kernel being tested; the unit test
checks the formula against a numeric integral and the geometry check compares
the kernel's volumes to it.

Pure arithmetic; imported by `test_volume_review.py` (plain CPython) and by
`volume_extract_check.py` (FoamCADCmd).
"""

from __future__ import annotations

import math


def sphere_volume(radius: float) -> float:
    return 4.0 / 3.0 * math.pi * radius ** 3


def port_outside_sphere(R: float, r: float, L: float) -> float:
    """Volume of a radius-r cylinder, axis through the sphere centre, from the
    centre out to length L, that lies outside a sphere of radius R."""
    if not (0.0 < r < R < L):
        raise ValueError("need 0 < r < R < L")
    return math.pi * r * r * L - (2.0 * math.pi / 3.0) * (R ** 3 - (R * R - r * r) ** 1.5)


def plenum_volume(R: float, r: float, port_lengths) -> float:
    """Sphere plus the outside-the-sphere part of each port."""
    return sphere_volume(R) + sum(port_outside_sphere(R, r, L) for L in port_lengths)
