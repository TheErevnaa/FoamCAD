# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live Qt objects for GUI checks (BUG-4533, the BUG-2675 family).

PySide keeps the wrapper of a freed ``QWidgetItem`` registered at its old address. When Qt later allocates
another object there, ``QApplication.topLevelWidgets()`` or ``QAbstractItemView.model()`` can return that stale
wrapper, which has none of the expected methods, and the check fails with AttributeError. Every GUI check that
walks the top-level widgets or an item view's model goes through this module: a stale wrapper is dropped and its
address wrapped again as the expected class (the repair ``Gui/event_dispatch.rewrap`` makes for event filters),
and an entry that cannot be recovered is left out.
"""


def _shiboken():
    for name in ("shiboken6", "shiboken2"):
        try:
            return __import__(name)
        except ImportError:
            continue
    return None


def live(obj, base):
    """`obj` when it is a `base`; else the object at its address wrapped again as `base`; None if that fails."""
    if obj is None or isinstance(obj, base):
        return obj
    shiboken = _shiboken()
    if shiboken is None:
        return None
    try:
        address = shiboken.getCppPointer(obj)[0]
        shiboken.invalidate(obj)
        real = shiboken.wrapInstance(address, base)
    except Exception:  # noqa: BLE001 - not a shiboken wrapper, or nothing to wrap
        return None
    return real if isinstance(real, base) else None


def _qt():
    from PySide6 import QtCore, QtWidgets
    return QtCore, QtWidgets


def top_level_widgets():
    """``QApplication.topLevelWidgets()`` with stale wrappers repaired and unrecoverable entries left out."""
    _, QtWidgets = _qt()
    out = []
    for item in QtWidgets.QApplication.topLevelWidgets():
        widget = live(item, QtWidgets.QWidget)
        if widget is not None:
            out.append(widget)
    return out


def view_model(view):
    """``view.model()`` as a live QAbstractItemModel, or None (no model, or a stale wrapper that cannot be recovered)."""
    QtCore, _ = _qt()
    return live(view.model(), QtCore.QAbstractItemModel)
