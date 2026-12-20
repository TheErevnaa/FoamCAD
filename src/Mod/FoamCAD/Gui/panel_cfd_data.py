# SPDX-License-Identifier: LGPL-2.1-or-later
"""F24: one "CFD data" panel (FoamMesh hand-off, 2026-12-06).

Beside the pairs panel: a tree of the CAD data FoamMesh receives (``PUB.FOAMMESH_MEASURE``, the ``setup`` block),
grouped rotating parts / domain / surfaces / regions / datums. It shows what will be sent, in the hand-off's units.
Selecting a row shows it in the 3D view (the rotor axis through its centre, the flow axis and domain bounds, a
surface's normal, a region's bounds and inside point, a datum). "Re-measure" asks again ignoring the cache. Where a
value depends on a pick (the rotor bodies, the face or joint that gives the axis) the person changes it here from
the 3D selection (``SEM.VOLUME.SET_CAD_PICKS``). FoamCAD measures; nothing here proposes a setting.
"""

from __future__ import annotations

import FoamGui

try:
    from . import foammesh_model as model
    from .family_async import call
    from .i18n import tr
    from . import tool_guidance
    from .panel_pairs import SceneMarks, dock_beside_regions, facade, gate
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import foammesh_model as model  # type: ignore[no-redef]
    from family_async import call  # type: ignore[no-redef]
    from i18n import tr  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]
    from panel_pairs import SceneMarks, dock_beside_regions, facade, gate  # type: ignore[no-redef]

DOCK_NAME = "FoamCADCfdData"
PAIRS_DOCK = "FoamCADPairs"
ENTITY_ROLE = 32 + 7  # Qt.UserRole + 7: the entity dict of a row


def _qt():
    from PySide import QtCore, QtGui  # noqa: PLC0415 - FoamCAD's Qt shim

    return QtCore, QtGui


def _commands():
    try:
        from . import commands  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        import commands  # type: ignore[no-redef]  # noqa: PLC0415
    return commands


def _find_dock():  # pragma: no cover - requires a GUI session
    _QtCore, QtGui = _qt()
    window = FoamGui.getMainWindow()
    return None if window is None else window.findChild(QtGui.QDockWidget, DOCK_NAME)


def show_cfd_data_panel():  # pragma: no cover - requires a GUI session
    """Open (or focus) the CFD data dock and measure."""
    _QtCore, QtGui = _qt()
    existing = _find_dock()
    if existing is not None:
        existing.show()
        existing.raise_()
        measure(existing)
        return existing

    window = FoamGui.getMainWindow()
    dock = QtGui.QDockWidget(tr("FoamCAD CFD Data"), window)
    dock.setObjectName(DOCK_NAME)
    body = QtGui.QWidget(dock)
    layout = QtGui.QVBoxLayout(body)
    layout.setContentsMargins(4, 4, 4, 4)
    layout.setSpacing(2)
    note = QtGui.QLabel(body)
    tool_guidance.set_note(
        note, tr("What FoamMesh receives, measured from the model."),
        tr("What FoamMesh receives, measured from the model. FoamCAD measures; it sets no "
        "speed, direction of rotation or boundary value."))
    note.setWordWrap(True)
    layout.addWidget(note)
    tree = QtGui.QTreeWidget(body)
    tree.setObjectName("FoamCADCfdDataTree")
    tree.setColumnCount(2)
    tree.setHeaderLabels([tr("Item"), tr("Value")])
    tree.setSelectionMode(QtGui.QAbstractItemView.SingleSelection)
    layout.addWidget(tree, 1)
    status = QtGui.QLabel("", body)
    status.setObjectName("FoamCADCfdDataStatus")
    status.setWordWrap(True)
    layout.addWidget(status)

    buttons = QtGui.QHBoxLayout()
    dock._foamcad_buttons = {}
    for key, label, tip, slot in (
        ("Remeasure", "Re-measure", "Measure everything again from the current model", lambda: measure(dock, True)),
        ("RotorBodies", "Rotor Bodies from Selection",
         "Set the selected rotating part's rotor bodies to the bodies selected in the 3D view",
         lambda: set_pick(dock, "rotor_bodies")),
        ("AxisSource", "Axis from Selection",
         "Set the face (or joint) that gives the selected rotating part its axis to the one selected in the 3D view",
         lambda: set_pick(dock, "axis_source")),
    ):
        button = QtGui.QPushButton(tr(label), body)
        button.setObjectName("FoamCADCfdData" + key)
        button._foamcad_tip = tr(tip)
        button.setToolTip(button._foamcad_tip)
        button.clicked.connect(slot)
        buttons.addWidget(button)
        dock._foamcad_buttons[key] = button
    layout.addLayout(buttons)

    dock.setWidget(body)
    dock._foamcad_tree = tree
    dock._foamcad_status = status
    dock._foamcad_marks = SceneMarks()
    dock._foamcad_to_model = 1000.0
    tree.itemSelectionChanged.connect(lambda: _selected(dock))
    dock.visibilityChanged.connect(lambda shown: None if shown else dock._foamcad_marks.clear())
    dock.destroyed.connect(lambda *_: dock._foamcad_marks.clear())
    dock_beside_regions(dock)
    pairs = window.findChild(QtGui.QDockWidget, PAIRS_DOCK)
    if pairs is not None:
        window.tabifyDockWidget(pairs, dock)
        dock.raise_()
    measure(dock)
    try:
        from .panel import follow_document  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from panel import follow_document  # type: ignore[no-redef]  # noqa: PLC0415
    follow_document(DOCK_NAME, measure)
    return dock


def measure(dock, remeasure=False):  # pragma: no cover - requires a GUI session
    from foamcad.facade import ExecutionMode  # noqa: PLC0415

    fac = facade()
    _gate_buttons(dock, fac)
    reason = model.unavailable(fac, model.MEASURE)
    if reason:
        dock._foamcad_tree.clear()
        dock._foamcad_status.setText(tr(reason))
        return None
    dock._foamcad_status.setText(tr("Measuring..."))
    params = {"remeasure": True} if remeasure else {}
    return call(_commands().invoke, model.MEASURE, lambda result: fill(dock, result),
                mode=ExecutionMode.DRY_RUN, **params)


def fill(dock, result):  # pragma: no cover - requires a GUI session
    _QtCore, QtGui = _qt()
    try:
        dock.objectName()
    except RuntimeError:
        return
    payload = model.find_payload(result)
    tree = dock._foamcad_tree
    tree.clear()
    dock._foamcad_marks.clear()
    if payload is None:
        dock._foamcad_status.setText(tr("The measurement returned nothing: {message}").format(
            message=model.result_message(result)))
        return
    setup, unit, to_model = model.pick_setup(payload)
    dock._foamcad_to_model = to_model
    count = 0
    for group, entities in model.cfd_rows(setup, _region_names()):
        top = QtGui.QTreeWidgetItem(tree, [tr(group), str(len(entities))])
        for entity in entities:
            item = QtGui.QTreeWidgetItem(top, [entity["label"], ""])
            item.setData(0, ENTITY_ROLE, entity)
            for key, text in entity["fields"]:
                child = QtGui.QTreeWidgetItem(item, [key, text])
                child.setData(0, ENTITY_ROLE, entity)
            count += 1
        top.setExpanded(bool(entities))
    tree.resizeColumnToContents(0)
    dock._foamcad_status.setText(tr("{n} item(s); lengths in {unit}, as sent. Select a row to see it in the 3D "
                                    "view.").format(n=count, unit=unit))
    _gate_buttons(dock, facade())


def _region_names() -> dict:  # pragma: no cover - requires a GUI session
    """D-B034-7: stable id -> display name of the active document's named regions, for the row labels."""
    fac = facade()
    try:
        rows = fac.named_regions() if fac is not None else ()
    except Exception:  # noqa: BLE001 - no regions to read: the rows keep their ids
        rows = ()
    return {str(row["sem_id"]): row["display_name"] for row in rows}


def _entity(dock):  # pragma: no cover - requires a GUI session
    items = dock._foamcad_tree.selectedItems()
    return items[0].data(0, ENTITY_ROLE) if items else None


def _selected(dock):  # pragma: no cover - requires a GUI session
    entity = _entity(dock)
    if not entity:
        dock._foamcad_marks.clear()
    else:
        dock._foamcad_marks.show(lines=model.cfd_lines(entity, dock._foamcad_to_model))
    _gate_buttons(dock, facade())


def _gate_buttons(dock, fac):  # pragma: no cover - requires a GUI session
    entity = _entity(dock) if dock._foamcad_tree.topLevelItemCount() else None
    is_rotor = bool(entity) and entity.get("kind") == "rotor" and bool(entity.get("pick"))
    b = dock._foamcad_buttons
    gate(b["Remeasure"], fac, model.MEASURE, needs_row=False)
    for key in ("RotorBodies", "AxisSource"):
        gate(b[key], fac, model.SET_CAD_PICKS, has_row=is_rotor)
        if b[key].isEnabled() is False and model.registered(fac, model.SET_CAD_PICKS) and not is_rotor:
            b[key].setToolTip("%s\n%s" % (b[key]._foamcad_tip, tr("Unavailable: select a rotating part first")))


def set_pick(dock, which):  # pragma: no cover - requires a GUI session
    entity = _entity(dock)
    if not entity or entity.get("kind") != "rotor" or not entity.get("pick"):
        dock._foamcad_status.setText(tr("Select a rotating part first."))
        return None
    selection = FoamGui.Selection.getSelectionEx()
    if which == "rotor_bodies":
        bodies = [entry.Object.Name for entry in selection]
        if not bodies:
            dock._foamcad_status.setText(tr("Select the rotor bodies in the 3D view first."))
            return None
        params = model.cad_pick_params(entity["pick"], rotor_bodies=bodies)
    else:
        sources = ["%s.%s" % (entry.Object.Name, sub) for entry in selection for sub in entry.SubElementNames
                   if sub.startswith("Face")] or [entry.Object.Name for entry in selection
                                                  if "Joint" in str(getattr(entry.Object, "TypeId", ""))
                                                  or "Joint" in entry.Object.Name]
        if len(sources) != 1:
            dock._foamcad_status.setText(tr("Select one face (or one joint) that gives the axis."))
            return None
        params = model.cad_pick_params(entity["pick"], axis_source=sources[0])
    return call(_commands().invoke, model.SET_CAD_PICKS, lambda _result: measure(dock, True), **params)

