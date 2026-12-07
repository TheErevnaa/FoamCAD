# SPDX-License-Identifier: LGPL-2.1-or-later
"""The display scene of a document (PLAN-028): scene settings, lights, dynamic grid.

``model`` is the contract (fields, defaults, limits, op names, light maths); ``objects`` makes and reads the
document objects; ``handlers`` are the ``CAD.SCENE.*`` facade operations. App side only: never imports Gui.
"""
