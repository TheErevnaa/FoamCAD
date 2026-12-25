# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI view state for surfaces and imprints derived from finished sketches."""

from __future__ import annotations

try:
    from ..foamcad.cad.sketch_surface import auto_process_sketch
except ImportError:
    from foamcad.cad.sketch_surface import auto_process_sketch  # type: ignore

__all__ = ["auto_process_sketch"]


class ViewProviderSketchRegion:
    """Give a derived Part feature its normal shape and edge representation.

    A newly created Part::FeaturePython has a ViewObject but no initialized
    display mode until a Python view proxy is attached.  The shape is valid
    while its scene graph is empty; reopening the file happens to initialize
    it, which made the solid appear only after reload.
    """

    def __init__(self, view_object):
        view_object.Proxy = self

    def attach(self, view_object):
        self.Object = view_object.Object

    def getDisplayModes(self, view_object):
        return []

    def getDefaultDisplayMode(self):
        return "Flat Lines"

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def ensure_region_display(obj):
    """Initialize a derived region's native view provider after GUI sync.

    Keep this in the GUI bridge so the CAD handler remains usable in
    FoamCADCmd.  Existing user-assigned providers and visibility choices are
    left alone; only the uninitialized view receives the default provider.
    """
    view = getattr(obj, "ViewObject", None)
    if view is None:
        return False
    if getattr(view, "Proxy", None) is not None:
        return False
    ViewProviderSketchRegion(view)
    return True


def ensure_document_region_displays(document):
    """Decorate regions created by a live agent's direct Facade operation."""
    if document is None:
        return
    for obj in document.Objects:
        if (obj.TypeId == "Part::FeaturePython"
                and (getattr(obj, "SourceSketch", None) is not None or hasattr(obj, "UsedAreas"))):
            ensure_region_display(obj)


__all__.extend(("ViewProviderSketchRegion", "ensure_region_display",
                "ensure_document_region_displays"))
