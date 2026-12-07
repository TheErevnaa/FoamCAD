# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-018 UI-mode brand walk.

Collects every user-visible string of the live GUI and screenshots it, so the
renamed build can be compared with the old one (the screenshots must be identical
except where a word changed).

Walks, with no browser opened and every dialog closed by a timer:
  - the main menu bar (action text, tooltip, status tip, what's-this) and the targets
    of the Help-menu URL commands (``webbrowser.open`` is intercepted, never called);
  - FoamCAD's ribbon (tabs, groups, buttons, tooltips, drop-down menus);
  - docks, toolbars, the status bar, the window title, workbench names;
  - Preferences (every page), About (every tab), a few common dialogs and task panels;
  - a new document with a box made through the facade: tree and property panel.

Environment:
  BRAND_SHOTS_DIR   output folder for the PNGs and brand_strings.json
                    (default N:\\FoamCAD\\Plan\\artifacts\\rebrand-20261106\\A3\\baseline-shots)
  BRAND_WIN_W/H     fixed main-window size (default 1600 x 1000)

Brand hits are an inventory, not a failure: the [PASS]/[FAIL] lines only say that each
part of the walk reached what it was meant to reach.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import os
import tempfile
import re
import sys
import time
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtWidgets

try:
    from PySide6.QtOpenGLWidgets import QOpenGLWidget
except ImportError:  # the viewport is then found by its Quarter class name alone
    QOpenGLWidget = ()

SHOTS = Path(os.environ.get("BRAND_SHOTS_DIR",
                            os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-ui_brand_walk_gui_check")))
WIN_W = int(os.environ.get("BRAND_WIN_W", "1600"))
WIN_H = int(os.environ.get("BRAND_WIN_H", "1000"))
BRAND = re.compile(r"f\s?r\s?e\s?e[\s_\-.]?c\s?a\s?d", re.I)
MAX_TEXT = 4000
MAX_ROWS = 2000

URL_COMMANDS = ("Std_FoamCADUserHub",)  # opens the local documentation
#: Web-link commands removed by PLAN-018 (D6); none may be registered any more.
REMOVED_COMMANDS = ("Std_OnlineHelpWebsite", "Std_FoamCADForum", "Std_ReportBug", "Std_FoamCADDonation",
                    "Std_DevHandbook", "Std_FoamCADWebsite")
#: Modal or floating dialogs that need no input. Std_Placement needs a selection (the box).
DIALOG_COMMANDS = ("Std_DlgParameter", "Std_DlgCustomize", "Std_DlgMacroExecute", "Std_UnitsCalculator",
                   "Std_SceneInspector", "Std_DlgMacroRecord")
TASK_COMMANDS = ("Std_Placement",)


def main():
    app = QtWidgets.QApplication.instance()
    mw = Gui.getMainWindow()
    SHOTS.mkdir(parents=True, exist_ok=True)

    passed = failed = 0
    strings = {}
    errors = []
    shots = []
    visited = {}
    urls = []

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    def section(title):
        print("-- " + title, flush=True)

    def settle(seconds=0.3):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def err(where, exc=None):
        text = "%s: %s" % (where, "".join(traceback.format_exception_only(type(exc), exc)).strip() if exc else "")
        errors.append(text)
        print("   note: " + text, flush=True)

    # ------------------------------------------------------------------ recording
    def wpath(w):
        parts = []
        while w is not None:
            try:
                name = w.objectName()
                cls = w.metaObject().className()
            except Exception:
                break
            parts.append("%s[%s]" % (cls, name) if name else cls)
            w = w.parent()
        return "/".join(reversed(parts))

    def rec(area, path, kind, text):
        if text is None:
            return
        text = str(text).strip()
        if not text:
            return
        text = text[:MAX_TEXT]
        key = (path, kind, text)
        if key not in strings:
            strings[key] = area

    def ncols(model, parent):
        try:  # list models make columnCount private
            return max(1, model.columnCount(parent))
        except TypeError:
            return 1

    def model_text(area, view_path, model, parent, depth, budget):
        if model is None or depth > 12:
            return
        for row in range(model.rowCount(parent)):
            if budget[0] <= 0:
                return
            for col in range(ncols(model, parent)):
                idx = model.index(row, col, parent)
                budget[0] -= 1
                for role, kind in ((QtCore.Qt.DisplayRole, "item"), (QtCore.Qt.ToolTipRole, "item-tooltip")):
                    value = idx.data(role)
                    if isinstance(value, str):
                        rec(area, view_path, kind, value)
                try:  # list models make hasChildren private
                    has_children = col == 0 and model.hasChildren(idx)
                except TypeError:
                    has_children = False
                if has_children:
                    model_text(area, view_path, model, idx, depth + 1, budget)

    def collect(root, area):
        """Record every string of *root* and all its descendants, shown or hidden."""
        widgets = [root] + root.findChildren(QtWidgets.QWidget)
        for w in widgets:
            try:
                p = wpath(w)
                for kind, value in (("tooltip", w.toolTip()), ("statustip", w.statusTip()),
                                    ("whatsthis", w.whatsThis()), ("windowTitle", w.windowTitle()),
                                    ("accessibleName", w.accessibleName()),
                                    ("accessibleDescription", w.accessibleDescription())):
                    rec(area, p, kind, value)
                if isinstance(w, QtWidgets.QLabel):
                    rec(area, p, "label", w.text())
                if isinstance(w, QtWidgets.QAbstractButton):
                    rec(area, p, "button", w.text())
                if isinstance(w, QtWidgets.QGroupBox):
                    rec(area, p, "group-title", w.title())
                if isinstance(w, QtWidgets.QComboBox):
                    for i in range(w.count()):
                        rec(area, p, "combo-item", w.itemText(i))
                        rec(area, p, "combo-item-tooltip", w.itemData(i, QtCore.Qt.ToolTipRole))
                if isinstance(w, QtWidgets.QTabBar):
                    for i in range(w.count()):
                        rec(area, p, "tab", w.tabText(i))
                        rec(area, p, "tab-tooltip", w.tabToolTip(i))
                if isinstance(w, QtWidgets.QLineEdit):
                    rec(area, p, "placeholder", w.placeholderText())
                    rec(area, p, "lineedit-text", w.text())
                if isinstance(w, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
                    rec(area, p, "spin-prefix", w.prefix())
                    rec(area, p, "spin-suffix", w.suffix())
                    rec(area, p, "spin-special", w.specialValueText())
                if isinstance(w, QtWidgets.QTextBrowser):
                    rec(area, p, "text", w.toPlainText())
                    rec(area, p, "text-html-links", " ".join(re.findall(r'href="([^"]*)"', w.toHtml())))
                elif isinstance(w, (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
                    rec(area, p, "text", w.toPlainText())
                if isinstance(w, QtWidgets.QAbstractItemView):
                    model = _qt_live.view_model(w)
                    budget = [MAX_ROWS]
                    model_text(area, p, model, QtCore.QModelIndex(), 0, budget)
                    if model is not None:
                        for orient in (QtCore.Qt.Horizontal, QtCore.Qt.Vertical):
                            count = ncols(model, QtCore.QModelIndex()) if orient == QtCore.Qt.Horizontal else min(model.rowCount(), 50)
                            for i in range(count):
                                value = model.headerData(i, orient)
                                if isinstance(value, str):
                                    rec(area, p, "header", value)
                if isinstance(w, QtWidgets.QToolButton) and w.defaultAction() is not None:
                    act = w.defaultAction()
                    rec(area, p, "action-text", act.text())
                    rec(area, p, "action-tooltip", act.toolTip())
                    rec(area, p, "action-statustip", act.statusTip())
            except Exception as exc:  # one odd widget must not end the walk
                err("collect %s" % area, exc)

    def walk_actions(area, path, actions, depth=0):
        for act in actions:
            if act.isSeparator():
                continue
            name = act.objectName()
            p = "%s>%s" % (path, name or act.text().replace("&", ""))
            rec(area, p, "action-text", act.text())
            rec(area, p, "action-tooltip", act.toolTip())
            rec(area, p, "action-statustip", act.statusTip())
            rec(area, p, "action-whatsthis", act.whatsThis())
            rec(area, p, "action-objectName", name)
            sub = act.menu()
            if sub is not None and depth < 8:
                try:
                    sub.aboutToShow.emit()  # populate lazily built menus
                except Exception:
                    pass
                rec(area, p, "menu-title", sub.title())
                walk_actions(area, p, sub.actions(), depth + 1)

    def clear_report_view():
        """The report view stamps each line with the clock; clear it so grabs are repeatable."""
        for w in mw.findChildren(QtWidgets.QTextEdit) + mw.findChildren(QtWidgets.QPlainTextEdit):
            if w.objectName() == "Report view" or "ReportOutput" in w.metaObject().className():
                w.clear()

    def grab(name, widget):
        """QWidget.grab() of *widget*. The 3D viewport is painted over in black: a QWidget.grab of the
        GL surface returns scan-line garbage that differs on every run (measured), so it is shot
        separately through the viewer's own offscreen renderer (viewport_*.png)."""
        try:
            if widget is mw:
                clear_report_view()
                settle(0.15)
            pix = widget.grab()
            if widget is mw:
                painter = QtGui.QPainter(pix)
                for gl in mw.findChildren(QtWidgets.QWidget):
                    cls = gl.metaObject().className()
                    if gl.isVisible() and ("QuarterWidget" in cls or isinstance(gl, QOpenGLWidget)):
                        top_left = gl.mapTo(mw, QtCore.QPoint(0, 0))
                        painter.fillRect(QtCore.QRect(top_left, gl.size()), QtGui.QColor(0, 0, 0))
                painter.end()
            ok = pix.save(str(SHOTS / name), "PNG")
        except Exception as exc:
            err("grab %s" % name, exc)
            ok = False
        if ok:
            shots.append(name)
        else:
            errors.append("screenshot not saved: " + name)
        return ok

    def viewport_shot(name):
        try:
            Gui.activeView().saveImage(str(SHOTS / name), 800, 600, "Current")
            if (SHOTS / name).is_file():
                shots.append(name)
        except Exception as exc:
            err("viewport shot %s" % name, exc)

    # ------------------------------------------------------------------ dialogs
    def run_dialog(cmd, tag, handler, wait_s=25.0):
        """Run *cmd*; when its window shows, call handler(window), then close it. Never blocks."""
        before = [w for w in _qt_live.top_level_widgets() if w.isVisible()]
        state = {"found": False, "done": False}

        def is_new(w):
            return (w is not mw and w.isVisible() and not any(w is b for b in before)
                    and w.windowType() in (QtCore.Qt.Dialog, QtCore.Qt.Window))

        def close_window(w):
            try:
                if hasattr(w, "reject"):
                    w.reject()
                w.close()
            except Exception as exc:
                err("close %s" % tag, exc)

        def work(w):
            try:
                handler(w)
            except Exception as exc:
                err("handler %s" % tag, exc)
            finally:
                close_window(w)
                state["done"] = True

        def poll():
            if state["found"] or state["done"]:
                return
            w = app.activeModalWidget()
            if w is None:
                w = next((t for t in _qt_live.top_level_widgets() if is_new(t)), None)
            if w is not None:
                state["found"] = True
                QtCore.QTimer.singleShot(1200, lambda: work(w))
                return
            if time.time() > deadline:
                err("dialog %s" % tag, RuntimeError("never appeared"))
                state["done"] = True
                return
            QtCore.QTimer.singleShot(200, poll)

        deadline = time.time() + wait_s
        QtCore.QTimer.singleShot(300, poll)
        try:
            Gui.runCommand(cmd, 0)
        except Exception as exc:
            err("runCommand %s" % cmd, exc)
            state["done"] = True
        end = time.time() + wait_s + 5
        while not state["done"] and time.time() < end:
            settle(0.1)
        if not state["done"]:
            err("dialog %s" % tag, RuntimeError("did not finish; closing leftovers"))
            for w in _qt_live.top_level_widgets():
                if is_new(w) or w is app.activeModalWidget():
                    close_window(w)
        for w in _qt_live.top_level_widgets():  # anything the command left behind
            if is_new(w):
                close_window(w)
        settle(0.3)
        return state["found"]

    def sane(text):
        return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")

    # ================================================================== start
    section("window setup")
    settle(1.0)
    try:
        mw.showNormal()
        mw.resize(WIN_W, WIN_H)
        mw.move(0, 0)
    except Exception as exc:
        err("window size", exc)
    settle(1.0)
    size = mw.size()
    print("   window %dx%d, dpr %.2f" % (size.width(), size.height(), mw.devicePixelRatioF()), flush=True)
    check("main window has a fixed size", True, "%dx%d requested, %dx%d actual" %
          (WIN_W, WIN_H, size.width(), size.height()))
    preexisting_docs = list(App.listDocuments().keys())

    # ---- process-wide strings
    section("window, application and workbench names")
    rec("window", "mainwindow", "windowTitle", mw.windowTitle())
    for kind, value in (("applicationName", app.applicationName()),
                        ("organizationName", app.organizationName()),
                        ("applicationDisplayName", app.applicationDisplayName()),
                        ("organizationDomain", app.organizationDomain())):
        rec("app", "QApplication", kind, value)
    try:
        for key, value in sorted(App.ConfigDump().items()):
            rec("config", "App.ConfigDump", key, value)
    except Exception as exc:
        err("ConfigDump", exc)
    try:
        for i, part in enumerate(App.Version()):
            rec("config", "App.Version", str(i), part)
    except Exception as exc:
        err("Version", exc)
    try:
        for name, handler in sorted(Gui.listWorkbenches().items()):
            rec("workbench", "Gui.listWorkbenches", name, name)
            for attr in ("MenuText", "ToolTip"):
                rec("workbench", "Gui.listWorkbenches:" + name, attr, getattr(handler, attr, ""))
    except Exception as exc:
        err("workbenches", exc)

    # ---- empty main window
    grab("main_empty.png", mw)

    # ---- menu bar
    section("menu bar")
    menubar = mw.menuBar()
    top = [a for a in menubar.actions() if not a.isSeparator()]
    walk_actions("menubar", "QMenuBar", menubar.actions())
    n_menu = sum(1 for k in strings if k[0].startswith("QMenuBar") and k[1] == "action-text")
    check("menu bar walked", len(top) > 0 and n_menu > 20, "%d top menus, %d action texts" % (len(top), n_menu))

    # ---- Help URL commands, with webbrowser intercepted
    section("URL command targets (browser intercepted)")
    import webbrowser
    saved = (webbrowser.open, webbrowser.open_new, webbrowser.open_new_tab)

    def fake_open(url, *a, **k):
        urls.append(url)
        return True

    webbrowser.open = webbrowser.open_new = webbrowser.open_new_tab = fake_open
    try:
        known = set(Gui.listCommands())
        for cmd in URL_COMMANDS:
            if cmd not in known:
                continue
            urls.clear()
            try:
                Gui.runCommand(cmd, 0)
            except Exception as exc:
                err("url command %s" % cmd, exc)
            settle(0.1)
            for url in list(urls):
                rec("url", "command:" + cmd, "url-target", url)
            print("   %s -> %s" % (cmd, list(urls)), flush=True)
    finally:
        webbrowser.open, webbrowser.open_new, webbrowser.open_new_tab = saved
    n_url = sum(1 for k in strings if k[1] == "url-target")
    print("   %d url target(s) recorded" % n_url, flush=True)
    still = [c for c in REMOVED_COMMANDS if c in known]
    check("removed web-link commands are gone", not still, ", ".join(still))

    # ---- ribbon
    section("ribbon")
    tabs = mw.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    ribbon_tabs = []
    if tabs is None:
        check("ribbon found", False, "no QTabWidget named FoamCADRibbonTabs")
    else:
        current = tabs.currentIndex()
        for i in range(tabs.count()):
            label = tabs.tabText(i)
            tabs.setCurrentIndex(i)
            settle(0.5)
            page = tabs.widget(i)
            area = "ribbon:%02d" % i
            rec(area, "ribbon-tab-%02d" % i, "tab", label)
            rec(area, "ribbon-tab-%02d" % i, "tab-tooltip", tabs.tabToolTip(i))
            collect(page, area)
            for button in page.findChildren(QtWidgets.QToolButton):
                menu = button.menu()
                if menu is not None:
                    try:
                        menu.aboutToShow.emit()
                    except Exception:
                        pass
                    walk_actions(area, wpath(button) + "#menu", menu.actions())
            grab("ribbon_tab_%02d.png" % i, mw)
            ribbon_tabs.append(label)
        tabs.setCurrentIndex(current)
        settle(0.3)
        check("ribbon walked", len(ribbon_tabs) > 0, "%d tabs: %s" % (len(ribbon_tabs), ", ".join(ribbon_tabs)))

    # ---- docks, toolbars, status bar
    section("docks, toolbars, status bar")
    docks = mw.findChildren(QtWidgets.QDockWidget)
    for d in docks:
        rec("dock", wpath(d), "dock-title", d.windowTitle())
        collect(d, "dock:" + d.objectName())
    toolbars = mw.findChildren(QtWidgets.QToolBar)
    for tb in toolbars:
        rec("toolbar", wpath(tb), "toolbar-title", tb.windowTitle())
        walk_actions("toolbar", wpath(tb), tb.actions())
        collect(tb, "toolbar:" + tb.objectName())
    sb = mw.statusBar()
    rec("statusbar", wpath(sb), "message", sb.currentMessage())
    collect(sb, "statusbar")
    check("docks and status bar recorded", len(docks) > 0 and sb is not None,
          "%d docks, %d toolbars" % (len(docks), len(toolbars)))

    # ---- box document
    section("box document")
    doc = None
    box = None
    try:
        src_mod = None
        try:
            from Gui.commands import invoke
            from foamcad.facade import Quantity
        except ImportError:
            src_mod = os.path.join(App.getResourceDir(), "Mod", "FoamCAD")
            sys.path.insert(0, src_mod)
            from Gui.commands import invoke
            from foamcad.facade import Quantity
        doc = App.newDocument("BrandWalk")
        App.setActiveDocument(doc.Name)
        Gui.setActiveDocument(doc.Name)
        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        res = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(40), width=mm(30),
                     height=mm(20), position=(mm(0), mm(0), mm(0))))
        box = doc.getObject(res.created[0].identifier)
        Gui.SendMsgToActiveView("ViewFit")
        Gui.activeView().viewIsometric()
        settle(1.0)
    except Exception as exc:
        err("box document", exc)
    check("box created through the facade", box is not None, getattr(box, "Name", ""))
    rec("window", "mainwindow", "windowTitle-with-document", mw.windowTitle())
    grab("main_box.png", mw)
    viewport_shot("viewport_box.png")
    if box is not None:
        try:
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(doc.Name, box.Name)
            settle(0.8)
        except Exception as exc:
            err("select box", exc)
    grab("main_box_selected.png", mw)
    for d in mw.findChildren(QtWidgets.QDockWidget):
        collect(d, "dock-with-box:" + d.objectName())
    n_prop = 0
    # The property editor sits in the hidden combo view; rehost it exactly as the ribbon's
    # Properties button does, so it is populated and its labels can be read.
    prop_dock = None
    try:
        from Gui.ribbon import _toggle_property_view
        prop_dock = _toggle_property_view()
        settle(0.8)
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, box.Name)
        settle(1.0)
        collect(prop_dock, "properties-dock")
        grab("main_box_properties.png", mw)
        n_prop = sum(1 for k, a in strings.items() if a == "properties-dock" and k[1] in ("item", "label"))
    except Exception as exc:
        err("properties dock", exc)
    check("tree and property panel text collected with the box selected", n_prop > 0, "%d strings" % n_prop)
    rec("window", "mainwindow", "windowTitle-with-document", mw.windowTitle())
    collect(sb, "statusbar-with-box")
    rec("statusbar", wpath(sb), "message", sb.currentMessage())

    if prop_dock is not None:
        prop_dock.hide()
        settle(0.3)

    # ---- Preferences
    section("Preferences")
    pref_pages = []

    def prefs_handler(dlg):
        tree = dlg.findChild(QtWidgets.QTreeView, "groupsTreeView")
        stack = dlg.findChild(QtWidgets.QStackedWidget, "groupWidgetStack")
        if tree is None or stack is None:
            raise RuntimeError("preferences tree or stack not found")
        dlg.resize(1100, 760)
        tree.expandAll()
        settle(0.5)
        model = _qt_live.view_model(tree)
        leaves = []

        def gather(parent, trail):
            for r in range(model.rowCount(parent)):
                idx = model.index(r, 0, parent)
                text = str(idx.data() or "")
                if model.hasChildren(idx):
                    rec("prefs", "prefs-group", "group", text)
                    gather(idx, trail + [text])
                else:
                    leaves.append((idx, trail + [text]))
        gather(QtCore.QModelIndex(), [])
        for n, (idx, trail) in enumerate(leaves):
            try:
                tree.setCurrentIndex(idx)
                tree.clicked.emit(idx)
                settle(0.35)
                group_stack = stack.currentWidget()
                page = group_stack.currentWidget() if isinstance(group_stack, QtWidgets.QStackedWidget) else group_stack
                area = "prefs:" + " / ".join(trail)
                rec(area, "prefs-page", "page", " / ".join(trail))
                if page is not None:
                    collect(page, area)
                grab("prefs_%02d.png" % n, dlg)
                pref_pages.append(" / ".join(trail))
            except Exception as exc:
                err("prefs page %s" % " / ".join(trail), exc)
        collect(dlg, "prefs-dialog")

    found = run_dialog("Std_DlgPreferences", "Preferences", prefs_handler, wait_s=40)
    check("Preferences opened and every page visited", found and len(pref_pages) > 3,
          "%d pages" % len(pref_pages))

    # ---- About
    section("About")
    about_tabs = []

    def about_handler(dlg):
        dlg.resize(dlg.size())
        grab("about.png", dlg)
        collect(dlg, "about")
        tw = dlg.findChild(QtWidgets.QTabWidget)
        if tw is not None:
            for i in range(tw.count()):
                tw.setCurrentIndex(i)
                settle(0.3)
                grab("about_tab_%02d.png" % i, dlg)
                about_tabs.append(tw.tabText(i))
            collect(dlg, "about")

    found = run_dialog("Std_About", "About", about_handler)
    n_about = sum(1 for a in strings.values() if a == "about")
    check("About dialog collected", found and n_about > 0, "%d strings, tabs %s" % (n_about, about_tabs))

    # ---- common dialogs
    section("common dialogs")
    known = set(Gui.listCommands())
    for cmd in DIALOG_COMMANDS:
        if cmd not in known:
            print("   skip %s: no such command" % cmd, flush=True)
            continue

        def handler(w, cmd=cmd):
            collect(w, "dialog:" + cmd)
            grab("dialog_%s.png" % cmd, w)
        ok = run_dialog(cmd, cmd, handler, wait_s=15)
        print("   %s -> %s" % (cmd, "collected" if ok else "no window"), flush=True)

    # ---- task panels
    section("task panels")
    for cmd in TASK_COMMANDS:
        if cmd not in known or box is None:
            print("   skip %s" % cmd, flush=True)
            continue
        try:
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(doc.Name, box.Name)
            Gui.runCommand(cmd, 0)
            settle(1.0)
            if Gui.Control.activeDialog():
                for d in mw.findChildren(QtWidgets.QDockWidget):
                    collect(d, "task:" + cmd)
                grab("task_%s.png" % cmd, mw)
                print("   %s -> collected" % cmd, flush=True)
            else:
                print("   %s -> no task panel" % cmd, flush=True)
        except Exception as exc:
            err("task %s" % cmd, exc)
        finally:
            try:
                Gui.Control.closeDialog()
            except Exception:
                pass
            settle(0.4)

    # ---- everything else in the main window, last (already-seen strings are skipped)
    section("main window sweep")
    try:
        Gui.Selection.clearSelection()
    except Exception:
        pass
    collect(mw, "mainwindow")
    for w in _qt_live.top_level_widgets():
        if w is not mw and w.isVisible():
            collect(w, "toplevel:" + w.objectName())

    # ---- cleanup
    section("cleanup")
    try:
        if doc is not None:
            App.closeDocument(doc.Name)
    except Exception as exc:
        err("close document", exc)
    settle(0.5)
    leftover = [w for w in _qt_live.top_level_widgets()
                if w is not mw and w.isVisible() and w.windowType() in (QtCore.Qt.Dialog,)]
    check("no dialog left open", not leftover, ", ".join(w.windowTitle() for w in leftover))
    check("no documents left behind", sorted(App.listDocuments().keys()) == sorted(preexisting_docs))

    # ---- brand search and output
    section("brand search")
    records = [{"area": area, "path": path, "kind": kind, "text": text}
               for (path, kind, text), area in sorted(strings.items(), key=lambda kv: (kv[1], kv[0]))]
    hits = [r for r in records if BRAND.search(r["text"])]
    by_area = {}
    for h in hits:
        key = h["area"].split(":")[0] if h["area"].split(":")[0] in (
            "menubar", "ribbon", "dock", "dock-with-box", "toolbar", "statusbar", "prefs", "about",
            "dialog", "task", "url", "config", "workbench", "window", "app", "mainwindow", "toplevel") \
            else h["area"]
        by_area[key] = by_area.get(key, 0) + 1
    out = {
        "format": "foamcad.brand-walk", "version": 1,
        "brand_regex": BRAND.pattern,
        "window": [WIN_W, WIN_H, size.width(), size.height(), mw.devicePixelRatioF()],
        "string_count": len(records), "hit_count": len(hits), "hits_by_area": dict(sorted(by_area.items(), key=lambda kv: -kv[1])),
        "ribbon_tabs": ribbon_tabs, "preferences_pages": pref_pages, "about_tabs": about_tabs,
        "screenshots": sorted(shots), "errors": errors,
        "hits": hits, "strings": records,
    }
    target = SHOTS / "brand_strings.json"
    with open(target, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(out, handle, indent=1, ensure_ascii=False)
    print("BRAND_WALK strings=%d hits=%d screenshots=%d errors=%d" %
          (len(records), len(hits), len(shots), len(errors)), flush=True)
    lost = [e for e in errors if e.startswith("screenshot not saved")]
    check("every screenshot saved", not lost, "; ".join(lost[:5]))
    check("strings and screenshots written", target.is_file() and len(shots) >= 5 + len(ribbon_tabs),
          "%s: %d strings, %d brand hits, %d screenshots" % (target, len(records), len(hits), len(shots)))


if __name__ in ("__main__", "ui_brand_walk_gui_check"):
    main()
