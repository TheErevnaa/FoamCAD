# SPDX-License-Identifier: LGPL-2.1-or-later
"""Bound custom input handling to the native 3D canvas, not its furniture."""

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def is_text_input(widget):
    """Include spin-box editors and native in-view dimension fields."""
    while widget is not None:
        if any(widget.inherits(name) for name in (
            'QLineEdit', 'QAbstractSpinBox', 'QTextEdit', 'QPlainTextEdit',
        )):
            return True
        widget = widget.parentWidget() if hasattr(widget, 'parentWidget') else None
    return False


def ticks_with_space(widget, QtCore):
    """BUG-5029: a list, table or tree whose chosen row has a check box: Space ticks it. The model tree keeps
    Space for Toggle Visibility (its boxes, an option, show the selection)."""
    if not widget.inherits('QAbstractItemView') or widget.inherits('Gui::TreeWidget'):
        return False
    index = widget.currentIndex()
    return index.isValid() and bool(index.flags() & QtCore.Qt.ItemIsUserCheckable) \
        and index.data(QtCore.Qt.CheckStateRole) is not None


def is_model_viewport(widget):
    """Only the render surface receives model gestures (one event, once).

    The main window's central widget also contains document tabs, Start pages
    and editors. Checking that ancestor is insufficient and allowed a ribbon
    click to be interpreted as a drag from a previous tree/viewport click.
    """
    if widget is None or not hasattr(widget, 'inherits'):
        return False
    if not any(widget.inherits(name) for name in ('QOpenGLWidget', 'QGLWidget')):
        return False
    parent = widget.parentWidget()
    while parent is not None:
        if parent.inherits('Gui::View3DInventorViewer'):
            return True
        parent = parent.parentWidget()
    return False


def current_tab(area):
    """The sub-window *area* shows, or None when it has none. BUG-5114: ``currentSubWindow()`` alone is None while Qt
    takes the main window for active but no sub-window for it: the keyboard was on the ribbon or in a panel when
    another program came in front, and FoamCAD became Qt's active window again. The one activated last is shown."""
    sub = area.currentSubWindow()
    if sub is None:
        from PySide6 import QtWidgets  # noqa: PLC0415

        # subWindowList() alone gives wrappers that die with the list, and a widget() taken from one dies with it
        tabs = area.findChildren(QtWidgets.QMdiSubWindow)
        history = area.subWindowList(area.WindowOrder.ActivationHistoryOrder) if tabs else []
        sub = history[-1] if history else None
    return sub


#: BUG-3415: the global point the GUI input tools last aimed a mouse event at, and where the real cursor was then.
_POINTER = {"at": None, "cursor": None}


def note_pointer(at, cursor):
    """The input tools sent a simulated mouse event at *at* while the real cursor was at *cursor*."""
    _POINTER.update(at=at, cursor=cursor)


def simulated_pointer(cursor):
    """The input tools' last pointer point while the real cursor is still where it was then (nobody moved the
    mouse since), else None: a control placed at the pointer (the minibar) follows simulated input as it follows
    the mouse, and a real mouse move takes over again."""
    at, then = _POINTER["at"], _POINTER["cursor"]
    return at if at is not None and then is not None and then == cursor else None


def pointer_at():  # pragma: no cover - GUI
    """(global point, FoamCAD widget under it) of the pointer, real or simulated (`simulated_pointer`)."""
    import FoamGui
    from PySide import QtGui, QtWidgets

    cursor = QtGui.QCursor.pos()
    at = simulated_pointer(cursor)
    if at is None:
        return cursor, QtWidgets.QApplication.widgetAt(cursor)
    window = FoamGui.getMainWindow()  # Qt's own geometry: another application's window may cover the point
    return at, (window.childAt(window.mapFromGlobal(at)) if window is not None else None)


def native_edit_active():
    import FoamGui

    document = FoamGui.activeDocument()
    return document is not None and document.getInEdit() is not None


def viewport_context_actions_enabled():
    """Allow the user's native RMB navigation/context behavior to remain selectable."""
    import FoamApp

    return FoamApp.ParamGet(
        "User parameter:BaseApp/Preferences/Mod/FoamCAD"
    ).GetBool("ViewportContextActions", True)


def set_viewport_context_actions(enabled):
    import FoamApp

    FoamApp.ParamGet(
        "User parameter:BaseApp/Preferences/Mod/FoamCAD"
    ).SetBool("ViewportContextActions", bool(enabled))


#: Text of the stock-menu entry that puts FoamCAD's right-click menu back (PLAN-016 5.1, BUG-1235).
USE_FOAMCAD_MENU = "Use FoamCAD menu"
_MARK = "_foamcad_native_return"


def offer_foamcad_menu(enabled, in_viewport, already):
    """Whether a stock popup gets the way back to FoamCAD's menu.

    Only a popup over the 3D canvas, only while FoamCAD's own menu is switched
    off (otherwise the stock menu is not on screen at all), and once per popup.
    A workbench manipulator cannot do this: under the None and Blank workbenches
    the stock 3D menu has no items for it to insert beside.
    """
    return bool(in_viewport) and not enabled and not already


_NATIVE_MENU = [None]


def install_native_menu_return():  # pragma: no cover - GUI
    """Add "Use FoamCAD menu" to the stock 3D-view menu, from one application filter, once."""
    from PySide import QtCore, QtGui, QtWidgets

    if _NATIVE_MENU[0] is not None:
        return _NATIVE_MENU[0]
    app = QtWidgets.QApplication.instance()
    if app is None:
        return None
    Action = getattr(QtGui, "QAction", None) or QtWidgets.QAction

    class NativeMenuReturn(QtCore.QObject):
        def eventFilter(self, watched, event, kind=None):  # noqa: N802 - Qt API
            # G-D7: isinstance, not inherits(): a stale non-QObject wrapper (QWidgetItem) can come in as `watched`
            if (event.type() if kind is None else kind) != QtCore.QEvent.Show or not isinstance(watched,
                                                                                               QtWidgets.QMenu):
                return False
            if not offer_foamcad_menu(viewport_context_actions_enabled(),
                                      is_model_viewport(watched.parentWidget()),
                                      bool(watched.property(_MARK))):
                return False
            watched.setProperty(_MARK, True)
            first = watched.actions()[0] if watched.actions() else None
            action = Action(USE_FOAMCAD_MENU, watched)
            action.setToolTip(tr("Show FoamCAD's right-click menu in the 3D view again"))
            action.triggered.connect(lambda: set_viewport_context_actions(True))
            separator = Action(watched)
            separator.setSeparator(True)
            if first is None:
                watched.addAction(action)
            else:
                watched.insertAction(first, action)
                watched.insertAction(first, separator)
            return False

    from . import event_dispatch  # noqa: PLC0415

    _NATIVE_MENU[0] = NativeMenuReturn(app)
    event_dispatch.install(app, _NATIVE_MENU[0], (QtCore.QEvent.Show,))  # BUG-2662
    return _NATIVE_MENU[0]


def navigation_style():
    import FoamApp

    value = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View").GetString(
        "NavigationStyle", "CADNavigationStyle"
    )
    return str(value).replace("NavigationStyle", "") or "CAD"  # i18n-ok: navigation style name


def pointer_help_text():
    # BUG-2881: the two menus are "FoamCAD actions" and the standard view menu
    menu = tr("FoamCAD actions") if viewport_context_actions_enabled() else tr("the standard view menu")
    return (
        tr("LMB: select a visible target. Shift+LMB adds a pick and never removes one; Ctrl+LMB toggles a "
           "pick.\nBox selection: status bar, More > Box select, then drag. Left to right selects what is enclosed; right to "
           "left what is touched; with a Face, Edge or Vertex filter, those elements.\nAlt+LMB: cycle overlapping "
           "targets. Double-click a face: tangent selection; triple-click: whole object.\nRMB: {menu}. "
           "Right-click on something outside the selection selects it first (the selection filter applies); "
           "right-click on a selected item keeps the selection. Ctrl+RMB and "
           "Shift+RMB clicks open the same menu; Ctrl/Shift+RMB drags pan and rotate. Enter or Done applies "
           "a value, and Esc cancels it before it closes the tool. Pull, Move, Offset, Fillet, Chamfer, Measure, "
           "naming and sketch-dimension tools also apply it when you click away, pick the next target, release a "
           "dragged handle or start another tool, while the change can run in the background; other tools apply "
           'only on Enter or Done.\nSwitch menus: the FoamCAD menu has "Use the standard view menu" (under '
           'its last rows); the standard view menu has "Use FoamCAD menu".\nMMB and wheel: FoamCAD\'s active {navigation_style} navigation '
           "profile. Change it in Preferences > Display > Navigation.\nWhile a sketch is open for editing, RMB "
           "is FoamCAD's Sketcher menu by design, and text fields keep their own input.").format(
            menu=menu, navigation_style=navigation_style())
    )


def show_pointer_help(parent=None):
    from PySide import QtWidgets

    QtWidgets.QMessageBox.information(parent, tr("Pointer help"), pointer_help_text())


def install_text_input_guard(window):
    """Keep printable keys in editors without consuming native mouse events."""
    if getattr(window, '_foamcad_text_input_guard', None) is not None:
        return
    from PySide import QtCore, QtWidgets

    class TextInputGuard(QtCore.QObject):
        def eventFilter(self, watched, event, kind=None):
            if (event.type() if kind is None else kind) != QtCore.QEvent.ShortcutOverride:
                return False
            # A focused button keeps Space (it presses it); the window's Space is Toggle Visibility (BUG-2950).
            # So does a list whose chosen row has a check box (BUG-5029).
            own_space = event.key() == QtCore.Qt.Key_Space and (
                isinstance(watched, QtWidgets.QAbstractButton) or ticks_with_space(watched, QtCore))
            if is_text_input(watched) or own_space:
                if not event.modifiers() & (QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier):
                    event.accept()
                    return True
            return False

    from . import event_dispatch  # noqa: PLC0415

    guard = TextInputGuard(window)
    event_dispatch.install(QtWidgets.QApplication.instance(), guard, (QtCore.QEvent.ShortcutOverride,))  # BUG-2662
    window._foamcad_text_input_guard = guard
