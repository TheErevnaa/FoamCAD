# SPDX-License-Identifier: LGPL-2.1-or-later
"""Relations checklist and move highlight for the intent-preserving edit dock (CR-05).

No geometry is decided here: `foamcad.direct.relations` infers the relations and
works out which walls follow an edit (`plan_edit`); this module only draws that
answer -- a checklist the user can override, and an orange overlay on the faces
that will move (translated by the edit, so it sits on the preview).
"""

from __future__ import annotations
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
try:
    from .result_text import facade_text
except ImportError:  # pragma: no cover - as above
    from result_text import facade_text  # type: ignore[no-redef]

#: Rows the checklist builds (BUG-535: was 60, the rest kept their default unseen). The list scrolls and
#: filters, so every relation of a body under relations.MAX_FACES is shown; this only bounds widget count.
MAX_ROWS = 5000
#: Height of the scrolling list, px, before it scrolls.
LIST_HEIGHT = 240
HIGHLIGHT = (1.0, 0.55, 0.10)

_NODE = [None]  # (scene graph root, overlay node)


def relation_rows(model, picked_faces):
    """Relations to list, those touching `picked_faces` first; capped at MAX_ROWS."""
    mine = {r.id for r in model.involving(picked_faces)}
    rows = sorted(model.relations, key=lambda r: (r.id not in mine, r.kind, r.id))
    return rows[:MAX_ROWS], max(0, len(rows) - MAX_ROWS)


def moving_faces(model, plan):
    """{face index: translation} for every face the plan moves (floors and steps included)."""
    from foamcad.direct.handlers import _grown
    out = {}
    for cid in plan.cylinders:
        vec = plan.moves.get(cid, (0.0, 0.0, 0.0))
        for f in _grown(model, list(model.cylinders[cid].faces) + model.flats_of([cid])):
            out.setdefault(f, vec)
    return out


def clear_highlight():
    entry = _NODE[0]
    _NODE[0] = None
    if entry is None:
        return
    root, node = entry
    try:
        root.removeChild(node)
    except Exception:  # noqa: BLE001 - the view may already be closed
        pass


def show_highlight(obj, face_moves):
    """Draw `obj`'s faces `face_moves` {index: (dx, dy, dz)} as an unpickable overlay."""
    import FoamGui
    from pivy import coin

    clear_highlight()
    if not face_moves:
        return
    view = FoamGui.activeDocument().activeView()
    node = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    node.addChild(pick)
    material = coin.SoMaterial()
    material.diffuseColor = HIGHLIGHT
    material.emissiveColor = HIGHLIGHT
    material.transparency = 0.35
    node.addChild(material)
    offset = coin.SoPolygonOffset()
    offset.factor = -2.0
    offset.units = -2.0
    node.addChild(offset)
    faces = obj.Shape.Faces
    for index, vec in sorted(face_moves.items()):
        if not 1 <= index <= len(faces):
            continue
        points, triangles = faces[index - 1].tessellate(0.1)
        if not triangles:
            continue
        part = coin.SoSeparator()
        move = coin.SoTranslation()
        move.translation.setValue(*vec)
        part.addChild(move)
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(points), [(p.x, p.y, p.z) for p in points])
        part.addChild(coords)
        shape = coin.SoIndexedFaceSet()
        indices = []
        for a, b, c in triangles:
            indices.extend((a, b, c, -1))
        shape.coordIndex.setValues(0, len(indices), indices)
        part.addChild(shape)
        node.addChild(part)
    root = view.getSceneGraph()
    root.addChild(node)
    _NODE[0] = (root, node)


def build_checklist(parent, rows, hidden, enabled, on_change):
    """A widget of one checkbox per relation; returns (widget, read) where
    read() -> the ticked relation ids (hidden rows keep their default state)."""
    from PySide import QtWidgets

    box = QtWidgets.QGroupBox(tr("Relations to maintain"), parent)
    box.setObjectName("FoamCADRelationsChecklist")
    layout = QtWidgets.QVBoxLayout(box)
    layout.setContentsMargins(6, 6, 6, 6)
    layout.setSpacing(2)
    checks = {}
    if not rows:
        layout.addWidget(QtWidgets.QLabel(tr("No relations inferred for this body."), box))
    holder = box
    if len(rows) > 8:
        # BUG-535: every row, in a list that scrolls, with a filter on the label text.
        search = QtWidgets.QLineEdit(box)
        search.setObjectName("FoamCADRelationsFilter")
        search.setPlaceholderText(tr("Filter %d relations (e.g. coaxial, Face12)") % len(rows))
        search.setClearButtonEnabled(True)
        layout.addWidget(search)
        scroll = QtWidgets.QScrollArea(box)
        scroll.setObjectName("FoamCADRelationsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setMaximumHeight(LIST_HEIGHT)
        holder = QtWidgets.QWidget(scroll)
        inner = QtWidgets.QVBoxLayout(holder)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(2)
        scroll.setWidget(holder)
        layout.addWidget(scroll)

        def apply_filter(text):
            words = str(text).lower().split()
            for check in checks.values():
                label = check.text().lower()
                check.setVisible(all(w in label for w in words))

        search.textChanged.connect(apply_filter)
        box._foamcad_filter = search
    for r in rows:
        check = QtWidgets.QCheckBox(facade_text(r.label), holder)
        check.setObjectName("FoamCADRelation_" + r.id)
        check.setChecked(r.id in enabled)
        check.setToolTip(tr("Off by default: tick to keep these walls mirrored; the edit is "
                         "refused if it would break it.") if r.data.get("opt_in") else
                         tr("Untick to release this relation: the edit may then break it, "
                         "and the result reports it as broken."))
        check.toggled.connect(lambda *_: on_change())
        holder.layout().addWidget(check)
        checks[r.id] = check
    if hidden > 0:
        note = QtWidgets.QLabel(tr("+{hidden} more relations keep their default state").format(hidden=hidden), box)
        layout.addWidget(note)
    status = QtWidgets.QLabel("", box)
    status.setObjectName("FoamCADRelationsStatus")
    status.setWordWrap(True)
    layout.addWidget(status)
    shown = set(checks)

    def read():
        ticked = [i for i, c in checks.items() if c.isChecked()]
        return ticked + [i for i in enabled if i not in shown]

    box._foamcad_checks = checks
    box._foamcad_status = status
    return box, read
