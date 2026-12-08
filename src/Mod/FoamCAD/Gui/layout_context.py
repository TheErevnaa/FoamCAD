# SPDX-License-Identifier: LGPL-2.1-or-later
"""Presentation-only task-panel lifecycle; never rewrites saved layouts."""

try:  # BUG-2459: display text follows the interface language
    from .i18n import keep_source, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import keep_source, tr  # type: ignore[no-redef]


class TaskVisibility:
    def __init__(self):
        self.editing = False
        self.idle_visible = False
        self.restore_visible = False

    def update(self, editing, visible, pinned=False):
        hide = False
        if editing and not self.editing:
            self.restore_visible = self.idle_visible
        elif self.editing and not editing:
            hide = not (self.restore_visible or pinned)
        elif not editing:
            self.idle_visible = visible
        self.editing = editing
        return hide


def stray_tasks(editing, dialog, visible, pinned=False):
    """BUG-4585/4636: whether the Tasks dock is showing with nothing in it (over the 3D view after New, or an
    empty strip beside Structure): out of edit, no task dialog, not pinned by the user. Docked, floating or
    overlaid, it is hidden; a task dialog shows it again (Control.showDialog)."""
    return visible and not (editing or dialog or pinned)


#: BUG-4636: the version of the Tasks placement; below it, Tasks moves to a tab beside Structure once.
TASKS_PLACEMENT_VERSION = 1


def place_tasks_beside_structure(window, dock):  # pragma: no cover - Qt integration
    """BUG-4636: Tasks as a tab of the Structure dock on the left, as SolidWorks' PropertyManager and
    SpaceClaim's Options; Structure stays the front tab while no task is open."""
    from PySide import QtCore, QtWidgets
    structure = window.findChild(QtWidgets.QDockWidget, 'FoamCADStructure')
    hidden = dock.isHidden()
    if dock.isFloating():
        dock.setFloating(False)
    if structure is None:
        window.addDockWidget(QtCore.Qt.LeftDockWidgetArea, dock)
    else:
        window.tabifyDockWidget(structure, dock)
        structure.raise_()
    dock.setHidden(hidden)


def install(window):  # pragma: no cover - Qt integration
    from PySide import QtCore, QtGui, QtWidgets
    import FoamApp
    import FoamGui
    if hasattr(window, '_foamcad_layout_context'):
        return window._foamcad_layout_context
    state = TaskVisibility()
    tracked = set()
    preferences = FoamApp.ParamGet('User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout')
    apply_idle_suggestions(FoamApp)

    def refresh():
        document = FoamGui.activeDocument()
        editing = document is not None and document.getInEdit() is not None
        if editing and not preferences.GetBool('SketchDetailsExpanded', False):
            # Collapse native lists once per panel instance. The header remains
            # available, and subsequent user expansion is never overridden.
            for panel in window.findChildren(QtWidgets.QWidget):
                if (panel.metaObject().className() not in
                        ('SketcherGui::TaskSketcherConstraints', 'SketcherGui::TaskSketcherElements')
                        or panel.property('foamcadDetailsInitialized') or not panel.isVisible()):
                    continue
                # QSint::TaskGroup has no Q_OBJECT, so Qt reports it as QFrame.
                # ActionGroup's layout is header, separator, content, animation.
                layout = panel.layout()
                content = layout.itemAt(2).widget() if layout and layout.count() > 2 else None
                if content is None:
                    continue
                panel.setProperty('foamcadDetailsInitialized', True)
                if content.isVisible():
                    QtCore.QMetaObject.invokeMethod(panel, 'showHide', QtCore.Qt.DirectConnection)
        dock = window.findChild(QtWidgets.QDockWidget, 'Tasks')
        if dock is None:
            return
        if dock not in tracked:
            tracked.add(dock)
            pin = QtGui.QAction(tr('Keep Tasks open after editing'), dock)
            pin.setCheckable(True)
            pinned = preferences.GetBool('TasksPinned', False)
            dock.setProperty('foamcadPinned', pinned)
            pin.setChecked(pinned)
            def set_pinned(value):
                dock.setProperty('foamcadPinned', value)
                preferences.SetBool('TasksPinned', value)
            pin.toggled.connect(set_pinned)
            dock.addAction(pin)
            dock.setContextMenuPolicy(QtCore.Qt.ActionsContextMenu)
            if preferences.GetInt('TasksPlacement', 0) < TASKS_PLACEMENT_VERSION:
                place_tasks_beside_structure(window, dock)
                preferences.SetInt('TasksPlacement', TASKS_PLACEMENT_VERSION)
        # the idle suggestions (task watchers) live in Tasks: with them on, an idle Tasks is not empty
        pinned = bool(dock.property('foamcadPinned')) or preferences.GetBool('IdleSuggestions', False)
        if state.update(editing, dock.isVisible(), pinned):
            dock.hide()
        elif stray_tasks(editing, bool(FoamGui.Control.activeDialog()), dock.isVisible(), pinned):
            dock.hide()

    last = [None]

    def tick():
        # D-08: nothing to do until edit mode, the document or a dock changes.
        from .statusbar import activity_stamp
        try:
            stamp = (activity_stamp(), tuple(dock.isVisible() for dock in tracked))
        except RuntimeError:  # a tracked dock was deleted
            tracked.clear()
            stamp = None
        if stamp is None or stamp[0] is None or stamp != last[0]:
            last[0] = stamp
            refresh()

    timer = QtCore.QTimer(window)
    timer.timeout.connect(tick)
    timer.start(100)
    from .idle_gate import manage  # BUG-2525: asleep while idle and out of edit; any activity starts it again
    manage(timer, quiet=lambda: last[0] is not None and last[0][0] is not None)
    window._foamcad_layout_context = timer
    from .startpage import install as install_startpage
    install_startpage(window)
    refresh()
    return timer


def apply_idle_suggestions(app):
    """Hide native workbench suggestions, without hiding real task dialogs."""
    preferences = app.ParamGet('User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout')
    enabled = preferences.GetBool('IdleSuggestions', False)
    app.ParamGet('User parameter:BaseApp/Preferences/General').SetBool('ShowTaskWatcher', enabled)


def reference_layout_preset(preferences):
    """Restore the full reference ribbon after the unapproved compact migration."""
    version = preferences.GetInt('ReferenceLayoutVersion', 0)
    if version < 3:
        preferences.SetString('Preset', 'all')
        preferences.SetInt('ReferenceLayoutVersion', 3)
    return preferences.GetString('Preset', 'all')


PRIMARY_TABS = frozenset({'File', 'Design', 'Sketch', 'Assembly', 'Prepare', 'Regions'})
#: UX-0.10: the 5-tab simple mode (the File menu stays on the quick-access bar).
SIMPLE_TABS = ('Sketch', 'Design', 'Display', 'Assembly', 'Measure')


#: D8 (R5-C2.5): the tab of FoamCAD workbench switches and developer tools.
DEVELOPER_TAB = 'Advanced'


def developer_tools_wanted(operating_mode, preference):
    """Whether the Advanced tab is offered: Advanced / Developer mode, or the preference."""
    return bool(preference) or str(operating_mode) in ('advanced', 'developer')


def visible_tab_labels(labels, mode='compact', pinned=(), current=None, developer=True):
    """Compute visibility without mutating the frozen ribbon tab order.

    With *developer* false the Advanced tab stays hidden whatever the preset,
    pin or current tab says; its commands remain reachable through Find Command.
    """
    if mode == 'all':
        shown = frozenset(labels)
    elif mode == 'simple':
        shown = frozenset(label for label in labels if label in SIMPLE_TABS)
    else:
        shown = frozenset(label for label in labels
                          if label in PRIMARY_TABS or label in pinned or label == current)
    return shown if developer else shown - {DEVELOPER_TAB}


def auto_hidden_groups(visible_labels):
    """BUG-1094: ribbon groups (``Tab/Group``) the layout hides because another visible tab has them.

    The Measure tab's Drawing group repeats the Drawing tab, so it shows only while that tab is
    hidden (the Simple preset, or Compact before a sheet exists) and never next to it.
    """
    return frozenset({'Measure/Drawing'}) if 'Drawing' in visible_labels else frozenset()


def _developer_wanted():  # pragma: no cover - Qt integration
    import FoamApp
    policy = getattr(FoamApp, '__foamcad_policy__', None)
    mode = str(getattr(getattr(policy, 'mode', None), 'value', 'standard'))
    return developer_tools_wanted(
        mode, FoamApp.ParamGet('User parameter:BaseApp/Preferences/Mod/FoamCAD').GetBool('ShowAdvancedTab', False))


def command_catalog(policy=None):
    """All ribbon routes, including variants: the built-ins in their stable
    specification order, then admitted extension tabs (ADR-EXT-001)."""
    from itertools import chain
    from .ribbon_extensions import iter_extension_buttons
    from .ribbon_spec import iter_buttons
    return tuple((f'{tab.label} / {group.label} / {button.label}', button.action)
                 for tab, group, button in chain(iter_buttons(), iter_extension_buttons(policy)))


def tab_key(tabs, index):
    """Stable identity of a ribbon tab: `ext:<id>/<tab>` or the built-in label."""
    from .i18n import tab_key as source_label  # tab text is translated; the key is not
    return getattr(tabs.widget(index), '_foamcad_ext_key', None) or source_label(tabs, index)


#: BUG-3414: the objectName of the ribbon's corner "More tools" button.
MORE_TOOLS_NAME = 'FoamCADMoreTools'


def _find_command(window):  # pragma: no cover - Qt integration
    # D-03: synonym/word-start ranked search with shortcuts and recent commands.
    from .command_search import show_dialog
    show_dialog(window)


def install_layout_menu(tabs, window):  # pragma: no cover - Qt integration
    from PySide import QtCore, QtGui, QtWidgets
    import FoamApp
    preferences = FoamApp.ParamGet('User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout')
    reference_layout_preset(preferences)
    button = QtWidgets.QToolButton(tabs)
    button.setObjectName(MORE_TOOLS_NAME)  # BUG-3414: the input tools address a control by objectName
    keep_source(button, 'More tools').setText(tr('More tools'))  # BUG-2550: retranslate re-labels these
    button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
    menu = QtWidgets.QMenu(button)
    keep_source(menu.addAction(tr('Find command…')), 'Find command…').triggered.connect(lambda: _find_command(window))
    import FoamGui
    keep_source(menu.addAction(tr('Keyboard shortcuts…')), 'Keyboard shortcuts…').triggered.connect(
        lambda: FoamGui.runCommand('FoamCAD_KeyboardShortcuts'))
    keep_source(menu.addAction(tr('Quick start…')), 'Quick start…').triggered.connect(lambda: FoamGui.runCommand('FoamCAD_QuickStart'))
    search_shortcut = QtGui.QShortcut('Ctrl+Shift+P', window)
    search_shortcut.activated.connect(lambda: _find_command(window))
    tabs._foamcad_search_shortcut = search_shortcut
    menu.addSeparator()

    def pinned_labels():
        return frozenset(filter(None, preferences.GetString('PinnedTabs', '').split(',')))

    def apply(mode, persist=True):
        if persist:
            preferences.SetString('Preset', mode)
        # Keys are read live: extension tabs come and go (ADR-EXT-001).
        keys = [tab_key(tabs, index) for index in range(tabs.count())]
        visible = visible_tab_labels(keys, mode, pinned_labels(),
                                     tab_key(tabs, tabs.currentIndex()), _developer_wanted())
        for index, key in enumerate(keys):
            tabs.setTabVisible(index, key in visible)
        shown = {key for index, key in enumerate(keys) if tabs.isTabVisible(index)}
        auto = auto_hidden_groups(shown)
        if auto != getattr(tabs, '_foamcad_auto_hidden', frozenset()):
            tabs._foamcad_auto_hidden = auto
            from . import ribbon_customize
            ribbon_customize.apply(tabs)
        compact_design = getattr(tabs, '_foamcad_design_compact', None)
        if compact_design is not None:
            compact_design.setCurrentIndex(1 if mode != 'all' else 0)

    tab_actions = []
    tabs_end = menu.addSeparator()

    def rebuild_tab_actions():
        for action in tab_actions:
            menu.removeAction(action)
            action.deleteLater()
        tab_actions.clear()
        for index in range(tabs.count()):
            key, text = tab_key(tabs, index), tabs.tabText(index)
            if key in PRIMARY_TABS or (key == DEVELOPER_TAB and not _developer_wanted()):
                continue
            action = QtGui.QAction(text, menu)
            def show_tab(_checked=False, wanted=key):
                for value in range(tabs.count()):
                    if tab_key(tabs, value) == wanted:
                        tabs.setTabVisible(value, True)
                        tabs.setCurrentIndex(value)
                        break
            action.triggered.connect(show_tab)
            pin = QtGui.QAction(tr("Pin {text}").format(text=text), menu)
            pin.setCheckable(True)
            pin.setChecked(key in pinned_labels())
            def set_pin(checked, wanted=key):
                pinned = set(pinned_labels())
                (pinned.add if checked else pinned.discard)(wanted)
                preferences.SetString('PinnedTabs', ','.join(sorted(pinned)))
                apply(preferences.GetString('Preset', 'all'), persist=False)
            pin.toggled.connect(set_pin)
            for item in (action, pin):
                menu.insertAction(tabs_end, item)
                tab_actions.append(item)

    rebuild_tab_actions()
    menu.aboutToShow.connect(rebuild_tab_actions)
    keep_source(menu.addAction(tr('Simple (5 tabs)')), 'Simple (5 tabs)').triggered.connect(lambda: apply('simple'))
    keep_source(menu.addAction(tr('Compact tools')), 'Compact tools').triggered.connect(lambda: apply('compact'))
    keep_source(menu.addAction(tr('All tools')), 'All tools').triggered.connect(lambda: apply('all'))
    menu.addSeparator()
    advanced = menu.addAction(tr('Show Advanced tab (developer tools)'))
    advanced.setCheckable(True)
    advanced.setChecked(_developer_wanted())
    advanced.setToolTip(tr('FoamCAD workbench switches, Python console, macros and parameter editor'))
    keep_source(advanced, 'Show Advanced tab (developer tools)',
                'FoamCAD workbench switches, Python console, macros and parameter editor')

    def toggle_advanced(checked):
        FoamApp.ParamGet('User parameter:BaseApp/Preferences/Mod/FoamCAD').SetBool('ShowAdvancedTab', checked)
        apply(preferences.GetString('Preset', 'all'), persist=False)
    advanced.toggled.connect(toggle_advanced)
    keep_source(menu.addAction(tr('Customize ribbon…')), 'Customize ribbon…').triggered.connect(
        lambda: __import__('Gui.ribbon_customize', fromlist=['show_dialog']).show_dialog(tabs, window))
    menu.addSeparator()
    details = menu.addAction(tr('Expand sketch details by default'))
    details.setCheckable(True)
    details.setChecked(preferences.GetBool('SketchDetailsExpanded', False))
    details.setToolTip(tr('Applies to the next drawing session; lists can also be expanded by their headers'))
    keep_source(details, 'Expand sketch details by default',
                'Applies to the next drawing session; lists can also be expanded by their headers')
    details.toggled.connect(lambda checked: preferences.SetBool('SketchDetailsExpanded', checked))
    suggestions = keep_source(menu.addAction(tr('Idle modeling suggestions')), 'Idle modeling suggestions')
    suggestions.setCheckable(True)
    suggestions.setChecked(preferences.GetBool('IdleSuggestions', False))
    def toggle_suggestions(checked):
        preferences.SetBool('IdleSuggestions', checked)
        apply_idle_suggestions(FoamApp)
    suggestions.toggled.connect(toggle_suggestions)
    tool_preferences = FoamApp.ParamGet('User parameter:BaseApp/Preferences/Mod/FoamCAD')
    for label, key in (('Tool guides', 'ShowToolGuides'), ('Separate distance ruler', 'ShowRuler')):
        action = menu.addAction(tr(label))
        action.setCheckable(True)
        action.setChecked(tool_preferences.GetBool(key, False))
        action.setToolTip(tr('Applies when the next modeling tool is opened'))
        keep_source(action, label, 'Applies when the next modeling tool is opened')
        action.toggled.connect(lambda checked, setting=key: tool_preferences.SetBool(setting, checked))
    button.setMenu(menu)
    tabs.setCornerWidget(button, QtCore.Qt.TopRightCorner)
    # This changes ribbon presentation only, never existing dock placement.
    apply(preferences.GetString('Preset', 'all'), persist=False)
    tabs._foamcad_layout_apply = lambda: apply(preferences.GetString('Preset', 'all'), persist=False)
    tabs.currentChanged.connect(lambda *_: tabs._foamcad_layout_apply())
    return button
