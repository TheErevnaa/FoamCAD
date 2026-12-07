# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3358 (W7-X10): Name, Layer and Plane in the Drafting Draw and Modify panels.

``DRAFT.DRAW`` takes ``name``, ``layer``, ``plane`` and ``plane_offset``; ``DRAFT.MODIFY`` takes ``name`` and
``layer`` for the copies it makes. The stock Draft task panels (X/Y/Z, Relative, Continue) had none of them. Each
Draw panel now ends with a "Placement" group (Name, Layer, Plane, Offset) and each Modify panel with Name and Layer:

* Plane sets Draft's working plane for this tool only (Top, Front or Side, moved by Offset along its normal), as
  ``plane`` does over MCP; the tool's end restores the previous plane (stock ``DraftTool.finish``).
* Name and Layer are applied inside the tool's own commit (one undo step with the object they name), with the
  facade's rule: the Label only when the commit makes exactly one object, the layer for every object it makes
  (``draft_2d._finish``). The stock Draft tools are native: they write the document themselves, so the two
  properties are written in the same native transaction rather than through a facade call, which would be a
  second undo step.
"""

from __future__ import annotations

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: The stock Draft tools (``DraftTool.featureName``) whose panel gets the group, and which fields it shows.
DRAW_TOOLS = ("Line", "Polyline", "Arc", "Circle", "Ellipse", "Rectangle", "Polygon", "Bspline", "BezCurve",
              "CubicBezCurve", "Point", "Text", "Dimension", "Label")
MODIFY_TOOLS = ("Move", "Rotate", "Scale", "Offset", "Mirror", "Clone")
STRIP = "FoamCADDraftPlacement"
#: Plane choices: the label shown (through tr) -> the WorkingPlane method (None keeps the current plane).
PLANES = (("(current)", None), ("XY (Top)", "set_to_top"),  # i18n-ok: shown through tr() in attach
          ("XZ (Front)", "set_to_front"), ("YZ (Side)", "set_to_side"))  # i18n-ok: shown through tr() in attach


def strip_kind(feature_name):
    """'draw', 'modify' or None: which group a Draft tool's panel gets (pure)."""
    name = str(feature_name or "")
    return "draw" if name in DRAW_TOOLS else "modify" if name in MODIFY_TOOLS else None


def plane_method(choice):
    """The WorkingPlane method a Plane choice calls, None for "(current)" (pure)."""
    for label, method in PLANES:
        if choice == label:
            return method
    raise ValueError(tr("there is no plane {choice}").format(choice=choice))


def placement_plan(created, name, layer):
    """What the commit writes (pure): ``(label target or None, layer targets)``. *created*: object names the commit
    made, layers excluded by the caller. As ``DRAFT.DRAW``/``DRAFT.MODIFY``: the Label only for a single new
    object, the layer for each."""
    created = list(created)
    label = created[0] if str(name or "").strip() and len(created) == 1 else None
    return label, (created if layer else [])


#: The panel's values while a tool runs (one Draft tool at a time).
_STATE = {"name": "", "layer": None, "before": None, "strip": None}


def wants_commit_hook(state):
    """Whether a Draft commit is wrapped (pure): the group is showing and names a label or a layer."""
    return state.get("strip") is not None and bool(str(state.get("name") or "").strip() or state.get("layer"))


def wrap_commit(func, name, layer):
    """The Draft commit strings with the Name/Layer step added (pure). The commit runs later, at the tool's end,
    after the panel is gone, so the values travel in the strings. A trailing recompute stays last, because
    ``DraftTool.finish`` moves it out of the transaction."""
    func = list(func)
    tail = [func.pop()] if func and "recompute" in func[-1] else []
    call = "_foamcad_placement.apply(name={!r}, layer={!r})".format(str(name or "").strip(), layer or None)
    return (["import Gui.draft_placement as _foamcad_placement", "_foamcad_placement.mark()"] + func + [call]
            + tail)


def mark():  # pragma: no cover - GUI (runs inside the Draft commit)
    import FoamApp  # noqa: PLC0415

    doc = FoamApp.ActiveDocument
    _STATE["before"] = {o.Name for o in doc.Objects} if doc is not None else None


def _is_layer(obj):
    return hasattr(getattr(obj, "Proxy", None), "addObject") and getattr(obj.Proxy, "Type", "") == "Layer"


def apply(name="", layer=None):  # pragma: no cover - GUI (runs inside the Draft commit, before it closes)
    import FoamApp  # noqa: PLC0415

    doc = FoamApp.ActiveDocument
    before, _STATE["before"] = _STATE["before"], None
    if doc is None or before is None:
        return
    created = [o.Name for o in doc.Objects if o.Name not in before and not _is_layer(o)]
    label, on_layer = placement_plan(created, name, layer)
    if label is not None:
        doc.getObject(label).Label = str(name).strip()
    target = doc.getObject(layer) if layer else None
    if target is not None and _is_layer(target):
        group = list(target.Group)  # as the stock Layer.addObject: each new object appended once
        group += [doc.getObject(n) for n in on_layer if doc.getObject(n) not in group]
        target.Group = group


def _layers(doc):
    return [(o.Name, o.Label) for o in (doc.Objects if doc is not None else ()) if _is_layer(o)]


def attach(toolbar):  # pragma: no cover - GUI
    """Add the group to the Draft panel *toolbar* just built (``DraftToolBar.taskUi``)."""
    import FoamApp  # noqa: PLC0415
    from PySide import QtWidgets  # noqa: PLC0415

    _STATE.update(name="", layer=None, strip=None)
    kind = strip_kind(getattr(getattr(FoamApp, "activeDraftCommand", None), "featureName", None))
    layout = getattr(toolbar, "layout", None)
    if kind is None or layout is None:
        return
    box = QtWidgets.QGroupBox(tr("Placement"), toolbar.baseWidget)
    box.setObjectName(STRIP)
    form = QtWidgets.QFormLayout(box)
    name = QtWidgets.QLineEdit(box)
    name.setObjectName(STRIP + "_name")
    name.setPlaceholderText(tr("Draft default"))
    name.setToolTip(tr("Label of the new object (a single object; copies of several keep their own)"))
    name.textChanged.connect(lambda text: _STATE.update(name=str(text)))
    form.addRow(tr("Name"), name)
    layers = _layers(FoamApp.ActiveDocument)
    layer = QtWidgets.QComboBox(box)
    layer.setObjectName(STRIP + "_layer")
    labels = [label for _name, label in layers]
    layer.addItem(tr("(none)"))
    layer.addItems([label if labels.count(label) == 1 else "%s (%s)" % (label, name)  # i18n-ok: document data
                    for name, label in layers])
    layer.setToolTip(tr("Draft layer the new objects go on"))
    names = [None] + [name for name, _label in layers]
    layer.currentIndexChanged.connect(lambda index: _STATE.update(layer=names[max(index, 0)]))
    form.addRow(tr("Layer"), layer)
    if kind == "draw":
        plane = QtWidgets.QComboBox(box)
        plane.setObjectName(STRIP + "_plane")
        plane.addItems([tr(label) for label, _method in PLANES])
        plane.setToolTip(tr("Working plane for this tool; the previous plane comes back when it ends"))
        offset = QtWidgets.QLineEdit("0 mm", box)
        offset.setObjectName(STRIP + "_plane_offset")
        offset.setToolTip(tr("Moves the plane along its normal"))

        def set_plane(*_args):
            _set_plane(PLANES[plane.currentIndex()][1], offset)

        plane.currentIndexChanged.connect(set_plane)
        offset.editingFinished.connect(set_plane)
        form.addRow(tr("Plane"), plane)
        form.addRow(tr("Offset"), offset)
    layout.addWidget(box)
    _STATE["strip"] = box
    box.destroyed.connect(lambda *_a: _STATE.update(strip=None))


def _set_plane(method, offset_field):  # pragma: no cover - GUI
    """Set Draft's working plane from the Plane and Offset fields; an unreadable offset is refused with the
    reason and changes nothing."""
    import FoamApp  # noqa: PLC0415

    from .statusbar import user_error  # noqa: PLC0415

    if method is None:
        return
    text = offset_field.text().strip() or "0 mm"  # i18n-ok: a quantity to parse, not display text
    try:
        distance = float(FoamApp.Units.Quantity(text).getValueAs("mm"))
    except Exception:  # noqa: BLE001 - any parse failure is a refusal
        user_error(tr("[FoamCAD] Draft plane: '{text}' is not a length; type a value such as 5 or 5 mm\n")
                   .format(text=text))
        offset_field.selectAll()
        return
    import WorkingPlane  # noqa: PLC0415

    getattr(WorkingPlane.get_working_plane(), method)(distance)


def install():  # pragma: no cover - GUI
    """Wrap ``DraftTool.commit`` so a commit made while the group names a label or layer also applies them, in
    the same transaction. Idempotent."""
    try:
        from draftguitools import gui_base_original  # noqa: PLC0415
    except ImportError:
        return False
    cls = gui_base_original.DraftTool
    if getattr(cls, "_foamcad_placement", False):
        return True
    stock = cls.commit

    def commit(self, name, func):
        if wants_commit_hook(_STATE) and isinstance(func, list) and func:
            func = wrap_commit(func, _STATE["name"], _STATE["layer"])
        return stock(self, name, func)

    cls.commit = commit
    cls._foamcad_placement = True
    return True


__all__ = ["DRAW_TOOLS", "MODIFY_TOOLS", "PLANES", "STRIP", "placement_plan", "plane_method", "strip_kind",
           "wants_commit_hook", "wrap_commit"]
