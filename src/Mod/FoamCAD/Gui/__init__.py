# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCAD GUI layer.

Architecture Contract 7: `foamcad/` must never import from here. The Worker
profile installs no Gui sources (19.5), and that separation is what makes
headless execution structurally possible rather than aspirational.
"""
