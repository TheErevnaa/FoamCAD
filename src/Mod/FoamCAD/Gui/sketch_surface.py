# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI view state for surfaces and imprints derived from finished sketches."""

from __future__ import annotations

try:
    from ..foamcad.cad.sketch_surface import auto_process_sketch
except ImportError:
    from foamcad.cad.sketch_surface import auto_process_sketch  # type: ignore

__all__ = ["auto_process_sketch"]


_vendor = [""]  # of the graphics card, once a view could be asked


def _light_backs(view_object, tries=25):
    """BUG-5197: a sheet whose outline runs clockwise shows its back. AMD drivers leave the backs of faces unlit under
    the shadow shader (its two-sided branch never runs there), so the sheet was nearly black. On such a card a sheet
    is drawn in its plain colour, unlit; selection and pre-selection colours are drawn as before."""
    try:
        import FoamGui
        from pivy import coin
        from PySide import QtCore
        from .scene_fx.shadows import _gl_context
    except ImportError:  # no GUI
        return
    try:
        if not _vendor[0]:
            view = FoamGui.getDocument(view_object.Object.Document.Name).ActiveView
            _vendor[0] = str(_gl_context(view).functions().glGetString(0x1F00) or "")  # GL_VENDOR
        root = view_object.RootNode if _vendor[0] else None
    except Exception:  # noqa: BLE001 - the view is still being made, or the sheet is gone
        root = None
    if root is None:
        if tries:
            QtCore.QTimer.singleShot(200, lambda: _light_backs(view_object, tries - 1))
        return
    if _vendor[0].startswith(("ATI", "AMD")) and not isinstance(root.getChild(0), coin.SoLightModel):
        light = coin.SoLightModel()
        light.model = coin.SoLightModel.BASE_COLOR
        light.setOverride(True)
        root.insertChild(light, 0)


class ViewProviderSketchRegion:
    """Give a derived Part feature its normal shape and edge representation.

    A newly created Part::FeaturePython has a ViewObject but no initialized
    display mode until a Python view proxy is attached.  The shape is valid
    while its scene graph is empty; reopening the file happens to initialize
    it, which made the solid appear only after reload.
    """

    def __init__(self, view_object):
        view_object.Proxy = self
        _light_backs(view_object)  # `attach` is not called when the view had a Proxy before

    def attach(self, view_object):
        self.Object = view_object.Object
        _light_backs(view_object)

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
    if getattr(view, "Proxy", None) not in (None, 0):  # 0: made by a worker, shown by the stock display
        return False
    from foamcad.cad.appearance_style import keep_look
    keep_look(view, lambda: ViewProviderSketchRegion(view))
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
