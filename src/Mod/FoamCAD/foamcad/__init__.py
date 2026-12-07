# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCAD document-side application layer.

Architecture Contract 7 rule: this package and everything under it must never
import from FoamCAD.Gui. The Worker build (Master Plan 19.5) loads App/ alone,
and headless parity (15.4, RG5) depends on that separation holding.

A test enforces the rule; see Test/test_layering.py.
"""

__version__ = "0.0.1"
__foamcad_stage__ = "FC0"
