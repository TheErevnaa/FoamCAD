# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCAD Structure dock built around FoamCAD's native document tree.

The document hierarchy has exactly one owner: ``Gui::TreeWidget``.  FoamCAD
hosts FoamCAD's existing ``TreePanel`` in its frozen five-tab shell instead of
copying document objects into a second, heuristic tree.  Consequently normal
FoamCAD view-provider behaviour -- including ``claimChildren()`` -- controls
lineage, visibility, selection, drag/drop, context menus, and refresh.

No document or semantic state is created or mutated by this module.
"""

from __future__ import annotations

import FoamGui

from .ribbon_spec import (
    STRUCTURE_GROUP_ORDER as GROUP_ORDER,
    STRUCTURE_TAB_ORDER as TAB_ORDER,
)
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tab_key, tr, trn
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tab_key, tr, trn  # type: ignore[no-redef]
try:  # BUG-2459: a role code as drawn
    from .result_text import role_text
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from result_text import role_text  # type: ignore[no-redef]


DOCK_NAME = "FoamCADStructure"
NATIVE_MODEL_DOCK_NAME = "Model"

#: A6-27: the item-data role that marks a tree item the live filter hid (and only those are shown again,
#: so an item the native tree hides itself stays hidden when the filter is cleared).
FILTER_ROLE = 0x0100 + 27


def filter_tree(root, text, role=FILTER_ROLE) -> int:
    """A6-27 live filter: hide every item whose label, and every descendant's label, lacks *text*.

    *root* is a ``QTreeWidgetItem``-like node (the tree's invisible root). Walked fresh on each call and
    holding no item between calls: the native tree recreates its items on its own schedule. Returns
    how many labels match; an empty *text* shows again exactly the items this filter hid."""
    term = (text or "").strip().lower()

    def visit(item, is_root=False):
        below = sum([visit(item.child(index)) for index in range(item.childCount())])
        own = bool(term) and term in str(item.text(0)).lower()
        if not is_root:
            if term and not own and not below:
                if not item.isHidden():
                    item.setHidden(True)
                    item.setData(0, role, True)
            elif item.data(0, role):
                item.setHidden(False)
                item.setData(0, role, None)
        return below + (1 if own else 0)

    return visit(root, is_root=True)


def group_rows(regions, selections) -> list:
    """A6-27 Groups tab: one ``(label, record)`` per named region, then per saved selection."""
    rows = []
    for row in regions:
        count = int(row.get("member_count", len(row.get("members") or ())))
        rows.append(("%s  (%s, %s)" % (row.get("display_name", "?"), role_text(row.get("role", "?")),  # i18n-ok: layout
                                       trn("%d face", "%d faces", count) % count), row))
    for row in selections:
        rows.append((tr("Saved selection: %s  (%d)") % (row.get("display_name", "?"),
                                                       int(row.get("member_count", 0))), row))
    return rows


#: BUG-2888: item-data roles of a Layers row: the layer's internal Name is Qt.UserRole; these hold its Label, the
#: tick state the row was filled with, and whether the row is being renamed in place.
LABEL_ROLE = 0x0100 + 28
CHECK_ROLE = 0x0100 + 29
RENAME_ROLE = 0x0100 + 30


def layer_row_text(label, count) -> str:
    """A Layers row: the layer's label and how many objects it holds."""
    return "%s  (%d)" % (label, int(count))  # i18n-ok: layout


def layer_change(renaming, old_label, text, was_checked, checked):
    """BUG-2888: what an edited Layers row asks for: ``("rename", label)`` after an in-place rename,
    ``("visible", bool)`` after a tick, or None (nothing changed, or a rename to an empty or the same label)."""
    if renaming:
        label = str(text or "").strip()
        return ("rename", label) if label and label != old_label else None
    if bool(checked) != bool(was_checked):
        return ("visible", bool(checked))
    return None


def is_layer(obj) -> bool:
    """A Draft/BIM layer (what Drafting > New Layer makes), which the Layers tab lists."""
    return getattr(getattr(obj, "Proxy", None), "Type", "") == "Layer"


def is_layer_container(obj) -> bool:
    """The Draft "Layers" folder object every layer is put in."""
    return getattr(getattr(obj, "Proxy", None), "Type", "") == "LayerContainer"


def layer_delete_objects(name, objects) -> list:
    """BUG-3366: what Delete layer removes: the layer, and the layer folder too when this was its last layer (an
    empty "Layers" folder was left in the tree). One CAD.DELETE, one undo step."""
    out = [name]
    for obj in objects:
        if is_layer_container(obj):
            members = [m.Name for m in (getattr(obj, "Group", ()) or ())]
            if name in members and all(m == name for m in members):
                out.append(obj.Name)
    return out


#: BUG-3366: the keys that tick or untick the chosen Layers row (Qt.Key_Space, Qt.Key_Select)
TOGGLE_KEYS = (0x20, 0x01010000)


def layer_key_toggles(key, checkable) -> bool:
    """BUG-3366: whether a key press on the Layers list flips the current row's tick."""
    return bool(checkable) and int(key) in TOGGLE_KEYS


#: BUG-2889: the hidden object that holds every named view since BUG-3070 (foamcad.cad.camera_ops.STORE_OBJECT).
CAMERA_STORE = "FoamCADCameras"


def lists_follow(obj, prop=None) -> bool:
    """BUG-2888/2889: whether a change to *obj* (its *prop*, or its creation/deletion when None) changes what the
    Layers or Views tab lists. A saved view lands in the camera store object, not in the document's Meta: the
    Views list followed only Meta, so Save view (whose command commits after the dialog closes) never showed."""
    if getattr(obj, "Name", "") == CAMERA_STORE:
        return prop is None or prop == CAMERA_STORE
    return is_layer(obj) and (prop is None or prop in ("Label", "Group", "Visibility"))


def _qt():
    try:
        from PySide import QtCore, QtWidgets  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from PySide import QtCore, QtGui  # type: ignore[no-redef]  # noqa: PLC0415

        QtWidgets = QtGui
    return QtCore, QtWidgets


def _add_action_page(tabs, key, label, actions):  # pragma: no cover - GUI
    """A side tab; *key* is its English name (objectName, tab data), *label* the translated text shown."""
    from .options_host import run_once  # noqa: PLC0415 - OD-1: one use

    _, QtWidgets = _qt()
    page = QtWidgets.QWidget(tabs)
    layout = QtWidgets.QVBoxLayout(page)
    for text, command, help_text in actions:
        button = QtWidgets.QPushButton(tr(text), page)
        button.setToolTip(tr(help_text))
        button.setObjectName("FoamCADStructure" + text.replace(" ", ""))
        # BUG-2888: a command name runs the command; a callable (the Layers and Views actions) is called
        button.clicked.connect(
            (lambda _checked=False, act=command: act()) if callable(command)
            else (lambda _checked=False, name=command: run_once(name))
        )
        layout.addWidget(button)
    layout.addStretch(1)
    # BUG-1542: the longest button page set the whole window's minimum height (248 px, above the
    # 516-px screen of the 200% case); a scroll area lets the page be shorter than its buttons.
    scroll = QtWidgets.QScrollArea(tabs)
    scroll.setObjectName("FoamCADStructureScroll" + key.replace(" ", ""))
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
    scroll.setWidget(page)
    index = tabs.addTab(scroll, label)
    tabs.tabBar().setTabData(index, key)  # BUG-2527: code finds a tab by its key (tab_key), never its text
    return page


def _native_tree_panel(window, QtWidgets):  # pragma: no cover - GUI
    """Return FoamCAD's one native model dock, TreePanel, and Gui::TreeWidget."""
    model = window.findChild(QtWidgets.QDockWidget, NATIVE_MODEL_DOCK_NAME)
    if model is None:
        raise RuntimeError(tr("FoamCAD native Model dock is unavailable"))
    tree = model.findChild(QtWidgets.QTreeWidget)
    if tree is None:
        raise RuntimeError(tr("FoamCAD native Gui::TreeWidget is unavailable"))
    panel = tree.parentWidget()
    if panel is None:
        raise RuntimeError(tr("FoamCAD native TreePanel is unavailable"))
    return model, panel, tree


def _keep_model_dock_hidden(window, model, QtCore, QtWidgets):  # pragma: no cover - GUI
    """M7 D-B074-6: Preferences OK stores the tree-view mode of the General page; in a new profile that changes the
    stored value, and the main window then shows its dock windows again (or rebuilds the Model dock), which brought
    back the emptied Model dock beside Structure. The Model dock, and any new one, is hidden again when it shows."""

    class _Guard(QtCore.QObject):
        def eventFilter(self, _watched, event):  # noqa: N802 - Qt API
            # ChildPolished: sent once a new child is fully made, before it first shows (ChildAdded comes from its
            # constructor, before it is a dock or has its name)
            child = event.child() if event.type() == QtCore.QEvent.ChildPolished else None
            if isinstance(child, QtWidgets.QDockWidget) and child.objectName() == NATIVE_MODEL_DOCK_NAME:
                self.watch(child)
                QtCore.QTimer.singleShot(0, self.hide_model)
            return False

        def watch(self, dock):
            dock.visibilityChanged.connect(lambda shown: shown and QtCore.QTimer.singleShot(0, self.hide_model))

        def hide_model(self):
            for dock in window.findChildren(QtWidgets.QDockWidget, NATIVE_MODEL_DOCK_NAME):
                dock.hide()

    guard = _Guard(window)
    guard.watch(model)
    window.installEventFilter(guard)
    return guard


def _route_properties(window, QtWidgets):  # pragma: no cover - GUI
    """BUG-5076: Properties of the tree menu (Std_Properties, Alt+Return) shows the Model dock, which the guard above
    hides at once, so nothing came up. The command has just run when this is called: show the Properties dock instead."""
    def shown(*_args):
        docks = [d for d in window.findChildren(QtWidgets.QDockWidget, NATIVE_MODEL_DOCK_NAME) if d.isVisible()]
        for dock in docks:
            dock.hide()
        if docks:
            from .ribbon import show_property_view  # noqa: PLC0415
            show_property_view()

    for action in FoamGui.Command.get("Std_Properties").getAction():
        action.triggered.connect(shown)


def _structure_page(tabs, native_panel, native_tree, QtWidgets):  # pragma: no cover - GUI
    page = QtWidgets.QWidget(tabs)
    layout = QtWidgets.QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    from .assembly_tree import install_toolbar
    install_toolbar(page, layout, native_tree, QtWidgets)
    native_panel.setParent(page)
    layout.addWidget(native_panel)
    tabs.addTab(page, tr("Structure"))
    return page


def install_structure():  # pragma: no cover - requires GUI
    QtCore, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME)
    if dock is not None:
        return dock

    native_model, native_panel, native_tree = _native_tree_panel(window, QtWidgets)

    dock = QtWidgets.QDockWidget(tr("Structure"), window)
    dock.setObjectName(DOCK_NAME)
    body = QtWidgets.QWidget(dock)
    layout = QtWidgets.QVBoxLayout(body)
    layout.setContentsMargins(2, 2, 2, 2)
    tabs = QtWidgets.QTabWidget(body)
    tabs.setObjectName("FoamCADStructureTabs")

    structure_page = _structure_page(tabs, native_panel, native_tree, QtWidgets)
    # BUG-2888: the Layers tab manages layers (the grid and axes toggles are view settings: Views tab, BUG-2862)
    layers_page = _add_action_page(tabs, "Layers", tr("Layers"), (
        ("New layer", _new_layer, "Create a layer (name and line width first); one undo step"),
        ("Add selection", _layer_add, "Put the selected objects on the chosen layer"),
        ("Rename", _layer_rename, "Rename the chosen layer in place (Enter keeps, Esc cancels)"),
        ("Delete layer", _layer_delete, "Delete the chosen layer; its objects stay"),
    ))
    selection_page = _add_action_page(tabs, "Selection", tr("Selection"), (
        ("Tangent chain", "FoamCAD_SelectTangent", "Select the faces tangent to the picked one"),
        ("Coplanar", "FoamCAD_SelectCoplanar", "Select the faces coplanar with the picked one"),
        ("Same radius", "FoamCAD_SelectSameRadius", "Select the faces with the picked face's radius"),
        ("Holes", "FoamCAD_SelectHoles", "Select the hole faces of the picked body"),
        ("Selection Rules", "FoamCAD_DirectSelectByRule", "Open the governed rule builder"),
        ("Save selection", "FoamCAD_SaveSelection", "Persist the current selection set"),
    ))
    groups_page = _add_action_page(tabs, "Groups", tr("Groups"), (
        ("Named Regions", "FoamCAD_NamedRegionsPanel", "Open semantic groups"),
        ("Feature Browser", "FoamCAD_FeatureBrowser", "Open document feature groups"),
    ))
    views_page = _add_action_page(tabs, "Views", tr("Views"), (
        ("Save view", _save_view, "Save the current camera under a name; it is listed above"),
        ("Isometric", "Std_ViewIsometric", "Turn the camera to the isometric view"),  # BUG-2862: it is isometric
        ("Fit all", "Std_ViewFitAll", "Fit the document in the viewport"),
        ("Section view", "FoamCAD_SectionPanel", "Open the governed section editor"),
        ("Toggle grid", "Draft_ToggleGrid", "Show or hide the drawing grid"),
        ("Toggle axes", "Std_AxisCross", "Show or hide the axis cross"),
    ))
    layout.addWidget(tabs)
    dock.setWidget(body)
    # A6-27: each side tab is a working list above its buttons, filled when the tab is shown.
    dock._foamcad_lists = {
        "Layers": _add_list(layers_page, "Layers", _fill_layers, _layer_toggled),
        "Selection": _add_list(selection_page, "Selection", _fill_selection, _selection_chosen),
        "Groups": _add_list(groups_page, "Groups", _fill_groups, _group_chosen),
        "Views": _add_list(views_page, "Views", _fill_views, _view_chosen),
    }
    tabs.currentChanged.connect(lambda index: _refresh_list(dock, tab_key(tabs, index)))
    _follow_picks(dock, tabs, QtCore)
    _follow_document(dock, tabs, QtCore)
    _install_live_filter(structure_page, native_tree, QtCore)

    # Testable provenance: this is the exact TreeWidget formerly hosted by the
    # native Model dock, not a second Python-created document model.
    dock._foamcad_tabs = tabs
    dock._foamcad_tree = native_tree
    dock._foamcad_native_tree = native_tree
    dock._foamcad_native_model = native_model
    dock._foamcad_native_panel = native_panel
    from .native_tree_states import install as _install_state_tips  # noqa: PLC0415
    dock._foamcad_state_tips = _install_state_tips(native_tree)  # BUG-630

    window.addDockWidget(QtCore.Qt.LeftDockWidgetArea, dock)
    dock.setMinimumWidth(275)
    native_model.hide()
    # M7 D-B074-6 / D-B092-1: OK in Preferences showed the emptied Model dock again; it is hidden when it shows
    dock._foamcad_model_guard = _keep_model_dock_hidden(window, native_model, QtCore, QtWidgets)
    _route_properties(window, QtWidgets)
    # Raise, don't merely add.  Qt tabifies docks that share an area, and a
    # tabbed dock that is not the current tab reports `isVisible() == False`.
    # That is not cosmetic here: FoamCAD's TreeWidget attaches its selection
    # observer on show and detaches it on hide, so a Structure dock left behind
    # another tab hosts a tree that no longer forwards selection to
    # `Gui::Selection` -- clicking geometry in the tree would stop selecting it
    # in the 3D view.
    dock.show()
    dock.raise_()
    try:  # BUG-2814/2887: the first-start layout (once; the window's saved state keeps the user's changes)
        from .dock_style import apply_default_layout  # noqa: PLC0415

        apply_default_layout(window)
    except Exception as exc:  # noqa: BLE001 - a layout preference never stops the dock
        from .statusbar import user_warning  # noqa: PLC0415

        user_warning(tr("[FoamCAD] default layout: %s\n") % kernel_words(exc))
    return dock


def _add_list(page, label, fill, chosen):  # pragma: no cover - GUI
    """A6-27: a list at the top of a side tab; *fill(list)* fills it, *chosen(item)* acts on a click."""
    QtCore, QtWidgets = _qt()
    widget = QtWidgets.QListWidget(page)
    widget.setObjectName("FoamCADStructureList" + label)
    widget.setAccessibleName(label + " list")
    page.layout().insertWidget(0, widget, 1)
    widget.setWordWrap(True)  # BUG-2889: a long row wraps instead of running out of the dock
    widget.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    widget._foamcad_fill = fill
    if label == "Layers":
        widget.itemChanged.connect(chosen)
        # BUG-2888: an in-place rename that was cancelled (Esc) gets its row text back
        widget.itemDelegate().closeEditor.connect(lambda *_args: _refresh_soon(widget))
        # BUG-3366: Space (or Select) on the chosen row flips its tick, as a click on the box does
        from .options_host import _event_filter  # noqa: PLC0415

        def toggle(_watched, event):
            kind = event.type()
            if kind not in (QtCore.QEvent.KeyPress, QtCore.QEvent.ShortcutOverride) \
                    or widget.state() == QtWidgets.QAbstractItemView.EditingState:
                return False
            item = widget.currentItem()
            if item is None or not layer_key_toggles(event.key(), item.flags() & QtCore.Qt.ItemIsUserCheckable):
                return False
            if kind == QtCore.QEvent.ShortcutOverride:
                event.accept()  # the list takes Space: the global Space shortcut (Toggle visibility) must not
                return True
            item.setCheckState(QtCore.Qt.Unchecked if item.checkState() == QtCore.Qt.Checked else QtCore.Qt.Checked)
            return True

        widget._foamcad_toggle_filter = _event_filter(toggle, widget)
        widget.installEventFilter(widget._foamcad_toggle_filter)
    else:
        widget.itemClicked.connect(chosen)
    return widget


def _refresh_list(dock, label):  # pragma: no cover - GUI
    QtCore, _ = _qt()
    widget = getattr(dock, "_foamcad_lists", {}).get(label)
    if widget is not None:
        # BUG-2888: a refill (the document changed) keeps the chosen row, so Rename or Delete acts on it
        current = widget.currentItem()
        chosen = current.data(QtCore.Qt.UserRole) if current is not None else None
        widget.blockSignals(True)
        try:
            widget.clear()
            widget._foamcad_fill(widget)
            for row in range(widget.count()) if isinstance(chosen, str) else ():
                if widget.item(row).data(QtCore.Qt.UserRole) == chosen:
                    widget.setCurrentRow(row)
                    break
        finally:
            widget.blockSignals(False)
    return widget


def _note(widget, text):  # pragma: no cover - GUI
    """A grey, unselectable line that says why a list is empty."""
    QtCore, QtWidgets = _qt()
    item = QtWidgets.QListWidgetItem(text, widget)
    item.setFlags(QtCore.Qt.NoItemFlags)
    return item


def _facade():  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    doc = FoamApp.ActiveDocument
    if doc is None:
        return None
    from .commands import session  # noqa: PLC0415

    return session(doc)


def _fill_groups(widget):  # pragma: no cover - GUI
    QtCore, QtWidgets = _qt()
    facade = _facade()
    rows = group_rows(facade.named_regions(), facade.selection_sets()) if facade is not None else []
    for text, record in rows:
        item = QtWidgets.QListWidgetItem(text, widget)
        item.setData(QtCore.Qt.UserRole, record)
    if not rows:
        _note(widget, tr("No named regions yet: Name Surface or Suggest Names creates them."))


def _group_chosen(item):  # pragma: no cover - GUI
    """A click selects the faces of the region or saved selection in the view; one without faces opens Named Regions."""
    QtCore, _ = _qt()
    record = item.data(QtCore.Qt.UserRole) or {}
    from .panel import region_refs  # noqa: PLC0415
    from .issue_list import show_refs  # noqa: PLC0415

    refs = region_refs(record)
    if refs:
        show_refs(refs, frame=False)
    else:
        FoamGui.runCommand("FoamCAD_NamedRegionsPanel")


def _fill_views(widget):  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    from .commands_views import view_names  # noqa: PLC0415

    names = view_names(FoamApp.ActiveDocument)  # BUG-2779: every camera in the document's one store
    for name in names:
        widget.addItem(name)
    if not names:
        # BUG-2862: the hint named a menu path that does not exist; the button is on this tab
        _note(widget, tr("No saved views: Save view below (or Display > Named Views > Save View) keeps the "
                         "current camera."))


def _view_chosen(item):  # pragma: no cover - GUI
    from .commands_views import restore_view  # noqa: PLC0415
    from .statusbar import user_error  # noqa: PLC0415

    try:
        restore_view(item.text())
    except ValueError as exc:
        user_error("[FoamCAD] %s\n" % kernel_words(exc))


def _fill_layers(widget):  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    QtCore, QtWidgets = _qt()
    doc = FoamApp.ActiveDocument
    layers = [obj for obj in (doc.Objects if doc is not None else ()) if is_layer(obj)]
    for layer in layers:
        item = QtWidgets.QListWidgetItem(layer_row_text(layer.Label, len(getattr(layer, "Group", ()) or ())), widget)
        item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
        visible = bool(getattr(layer, "Visibility", True))
        item.setCheckState(QtCore.Qt.Checked if visible else QtCore.Qt.Unchecked)
        item.setData(QtCore.Qt.UserRole, layer.Name)
        item.setData(LABEL_ROLE, layer.Label)
        item.setData(CHECK_ROLE, visible)
    if not layers:
        _note(widget, tr("No layers: New layer below creates one; Add selection puts the selected objects on it."))


def _layer_toggled(item):  # pragma: no cover - GUI
    """The tick shows or hides the layer (and its bodies) through CAD.VISIBILITY.SET; an in-place rename
    renames it through CAD.OBJECT.RENAME (BUG-2888)."""
    QtCore, _ = _qt()
    name = item.data(QtCore.Qt.UserRole)
    if not name:
        return
    renaming = bool(item.data(RENAME_ROLE))
    checked = item.checkState() == QtCore.Qt.Checked
    change = layer_change(renaming, item.data(LABEL_ROLE), item.text(), item.data(CHECK_ROLE), checked)
    widget = item.listWidget()
    widget.blockSignals(True)
    try:
        item.setData(RENAME_ROLE, False)
        item.setData(CHECK_ROLE, checked)
    finally:
        widget.blockSignals(False)
    if change is None:
        return
    from .commands import invoke  # noqa: PLC0415

    if change[0] == "rename":
        invoke("CAD.OBJECT.RENAME", then=lambda _result: _refresh_soon(widget), object=name, label=change[1])
    else:
        invoke("CAD.VISIBILITY.SET", objects=[name], visible=change[1])


def _structure_dock():  # pragma: no cover - GUI
    _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    return window.findChild(QtWidgets.QDockWidget, DOCK_NAME) if window is not None else None


def _refresh_soon(widget):  # pragma: no cover - GUI
    """Refill *widget* on the next event-loop turn (after the editor or command that changed it has finished)."""
    QtCore, _ = _qt()
    dock = _structure_dock()
    for key, listed in (getattr(dock, "_foamcad_lists", {}) or {}).items():
        if listed is widget:
            QtCore.QTimer.singleShot(0, lambda key=key: _refresh_list(dock, key))


def _new_layer():  # pragma: no cover - GUI
    """BUG-2888: the Drafting > New Layer card (name and line width, DRAFT.LAYER create, one undo step)."""
    from .commands_drafting import open_new_layer  # noqa: PLC0415

    return open_new_layer()


def _layer_action(action):  # pragma: no cover - GUI
    """BUG-2888: act on the chosen Layers row: ``add`` the selection to it, ``rename`` it in place, ``delete`` it.
    Every change goes through the facade (DRAFT.LAYER add, CAD.OBJECT.RENAME, CAD.DELETE): one undo step each."""
    QtCore, QtWidgets = _qt()
    from .statusbar import user_warning  # noqa: PLC0415

    dock = _structure_dock()
    widget = (getattr(dock, "_foamcad_lists", {}) or {}).get("Layers")
    # BUG-3366: the chosen row is a selected one; Qt keeps a current row after the selection is cleared, so
    # Add selection with no row chosen used to put the objects on that stale row (or say nothing)
    chosen = widget.selectedItems() if widget is not None else []
    item = chosen[0] if chosen else None
    name = item.data(QtCore.Qt.UserRole) if item is not None else None
    if not name:
        user_warning(tr("[FoamCAD] Layers: choose a layer in the list first\n"))
        return None
    from .commands import invoke  # noqa: PLC0415

    if action == "rename":
        widget.blockSignals(True)
        try:
            item.setData(RENAME_ROLE, True)
            item.setText(item.data(LABEL_ROLE) or "")
            item.setFlags(item.flags() | QtCore.Qt.ItemIsEditable)
        finally:
            widget.blockSignals(False)
        widget.editItem(item)
        return None
    if action == "add":
        picked = []
        for sel in FoamGui.Selection.getSelectionEx():
            obj = sel.Object
            if obj.Name != name and not is_layer(obj) and obj.Name not in picked:
                picked.append(obj.Name)
        if not picked:
            user_warning(tr("[FoamCAD] Layers: select the objects to put on the layer first\n"))
            return None
        return invoke("DRAFT.LAYER", then=lambda _result: _refresh_soon(widget), action="add", layer=name,
                      objects=picked)
    if action == "delete":
        import FoamApp  # noqa: PLC0415

        doc = FoamApp.ActiveDocument
        return invoke("CAD.DELETE", then=lambda _result: _refresh_soon(widget),
                      objects=layer_delete_objects(name, doc.Objects if doc is not None else ()))
    raise ValueError(action)


def _layer_add():  # pragma: no cover - GUI
    return _layer_action("add")  # i18n-ok: action code


def _layer_rename():  # pragma: no cover - GUI
    return _layer_action("rename")  # i18n-ok: action code


def _layer_delete():  # pragma: no cover - GUI
    return _layer_action("delete")  # i18n-ok: action code


def _save_view():  # pragma: no cover - GUI
    """BUG-2889: save the current camera under a name, then list it."""
    FoamGui.runCommand("FoamCAD_SaveNamedView")
    dock = _structure_dock()
    widget = (getattr(dock, "_foamcad_lists", {}) or {}).get("Views")
    if widget is not None:
        _refresh_soon(widget)


def _fill_selection(widget):  # pragma: no cover - GUI
    """The related selections of the picked face (the Suggestions engine, DIRECT.SELECT, read-only)."""
    QtCore, QtWidgets = _qt()
    from . import panel_suggest  # noqa: PLC0415

    obj, seed = panel_suggest._seed()
    if obj is None:
        _note(widget, tr("Select one face to list the faces related to it."))
        return
    waiting = _note(widget, tr("Counting related selections…"))
    token = widget._foamcad_token = object()

    def counted(counts):  # 2D.2: once every intent answered; a newer refresh drops this one
        if getattr(widget, "_foamcad_token", None) is not token:
            return
        widget.blockSignals(True)
        try:
            widget.takeItem(widget.row(waiting))
            rows = panel_suggest.offered(counts)
            for intent, _count, text in rows:
                item = QtWidgets.QListWidgetItem("%s: %s" % (panel_suggest.label(intent), text), widget)
                item.setData(QtCore.Qt.UserRole, (obj, seed, intent))
            if not rows:
                _note(widget, panel_suggest.summary(rows))
        finally:
            widget.blockSignals(False)

    panel_suggest.counts_for(obj, seed, counted)


def _selection_chosen(item):  # pragma: no cover - GUI
    QtCore, _ = _qt()
    data = item.data(QtCore.Qt.UserRole)
    if data:
        from . import panel_suggest  # noqa: PLC0415

        panel_suggest.apply_intent(*data)


_PICK_FOLLOWER = [None]


def _follow_picks(dock, tabs, QtCore):  # pragma: no cover - GUI
    """The Selection list follows the pick (debounced) while its tab is the one showing."""
    timer = QtCore.QTimer(dock)
    timer.setSingleShot(True)
    timer.setInterval(150)

    def refresh():
        if dock.isVisible() and tab_key(tabs, tabs.currentIndex()) == "Selection":
            _refresh_list(dock, "Selection")

    timer.timeout.connect(refresh)

    class _PickFollower:
        def _changed(self, *_args):
            if not timer.isActive():  # BUG-3163: one pending refresh per burst, not a timer restart per add
                timer.start()

        addSelection = removeSelection = setSelection = clearSelection = _changed  # noqa: N815 - FoamCAD API

    if _PICK_FOLLOWER[0] is not None:
        FoamGui.Selection.removeObserver(_PICK_FOLLOWER[0])
    _PICK_FOLLOWER[0] = _PickFollower()
    FoamGui.Selection.addObserver(_PICK_FOLLOWER[0])
    dock._foamcad_pick_timer = timer
    return timer


_DOC_FOLLOWER = [None]


def _follow_document(dock, tabs, QtCore):  # pragma: no cover - GUI
    """BUG-2888/2889: the Layers and Views lists follow the document (a layer made, renamed, filled, deleted or
    undone; a view saved), debounced, while their tab is showing and no row is being edited."""
    import FoamApp  # noqa: PLC0415

    _, QtWidgets = _qt()
    timer = QtCore.QTimer(dock)
    timer.setSingleShot(True)
    timer.setInterval(150)

    def refresh():
        key = tab_key(tabs, tabs.currentIndex())
        widget = dock._foamcad_lists.get(key)
        if key in ("Layers", "Views") and dock.isVisible() and widget is not None:
            if widget.state() == QtWidgets.QAbstractItemView.EditingState:
                timer.start()
            else:
                _refresh_list(dock, key)

    timer.timeout.connect(refresh)

    class _DocFollower:
        def slotCreatedObject(self, obj):  # noqa: N802 - FoamCAD API
            if lists_follow(obj):
                timer.start()

        slotDeletedObject = slotCreatedObject  # noqa: N815 - FoamCAD API

        def slotChangedObject(self, obj, prop):  # noqa: N802 - FoamCAD API
            if lists_follow(obj, prop):
                timer.start()

        def slotChangedDocument(self, _doc, prop):  # noqa: N802 - FoamCAD API
            if prop == "Meta":  # named views live in the document's Meta
                timer.start()

        def slotActivateDocument(self, _doc):  # noqa: N802 - FoamCAD API
            timer.start()

        def slotUndoDocument(self, _doc):  # noqa: N802 - FoamCAD API
            timer.start()

        slotRedoDocument = slotUndoDocument  # noqa: N815 - FoamCAD API

    if _DOC_FOLLOWER[0] is not None:
        FoamApp.removeDocumentObserver(_DOC_FOLLOWER[0])
    _DOC_FOLLOWER[0] = _DocFollower()
    FoamApp.addDocumentObserver(_DOC_FOLLOWER[0])
    dock._foamcad_doc_timer = timer
    return timer


def _install_live_filter(page, tree, QtCore):  # pragma: no cover - GUI
    """A6-27: "Find in tree" filters as you type (debounced); Enter still steps through the matches.

    The assembly labels under it show only while the document holds an assembly."""
    search = getattr(page, "_foamcad_assembly_search", None)
    if search is None:
        return None
    search.setPlaceholderText(tr("Filter the tree"))
    timer = QtCore.QTimer(search)
    timer.setSingleShot(True)
    timer.setInterval(200)
    timer.timeout.connect(lambda: filter_tree(tree.invisibleRootItem(), search.text()))
    search.textChanged.connect(lambda _text: timer.start())

    def assembly_labels():
        import FoamApp  # noqa: PLC0415

        doc = FoamApp.ActiveDocument
        # BUG-4824: asked of the document by type; walking its objects on every tree selection took 3.5 ms at 2,000
        wanted = doc is not None and bool(doc.findObjects("Assembly::AssemblyObject"))
        for name in ("_foamcad_assembly_context", "_foamcad_assembly_dof"):
            label = getattr(page, name, None)
            if label is not None:
                label.setVisible(wanted)

    tree.itemSelectionChanged.connect(assembly_labels)
    # BUG-5175: shown as soon as the rows are there; shown first by the click that selects, they moved every row
    # under the mouse
    shown = QtCore.QTimer(search)
    shown.setSingleShot(True)
    shown.timeout.connect(assembly_labels)
    tree.model().rowsInserted.connect(lambda *_a: shown.start(0))
    tree.model().rowsRemoved.connect(lambda *_a: shown.start(0))
    assembly_labels()
    page._foamcad_filter_timer = timer
    return timer


def toggle_structure():  # pragma: no cover - GUI
    """Show the Structure dock, or hide it when it is already showing.

    A dock this call had to create is already shown; toggling it would hide it
    on the first click (TD-L5 P2 #27).
    """
    _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    existed = window is not None and window.findChild(QtWidgets.QDockWidget, DOCK_NAME) is not None
    dock = install_structure()
    if dock is not None and existed:
        dock.setVisible(not dock.isVisible())
    if dock is not None and dock.isVisible():
        dock.raise_()
    return dock


def refresh_structure():  # pragma: no cover - GUI
    """Ask the native tree to repaint; FoamCAD owns its model and refresh."""
    _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME) if window else None
    if dock is not None:
        tree = dock._foamcad_native_tree
        tree.update()
        tree.viewport().update()
    return dock


__all__ = [
    "DOCK_NAME", "GROUP_ORDER", "TAB_ORDER", "install_structure", "layer_change", "layer_row_text",
    "refresh_structure", "toggle_structure",
]
