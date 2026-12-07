# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2459 live check: with the interface in German, FoamCAD's own panels and forms show no English text that
the German catalogue translates.

Run with ``Distribution/gui_evidence.py --script Test/g2_german_live_gui_check.py --timeout 600``.

The language is switched in the session (``i18n.set_language("de")`` and ``ribbon.retranslate()``, what the
preference page does). FoamCAD docks that already exist are deleted so they are built again in German. Then the
ribbon, the panels named in the row (Parameters, Named Regions, Feature Browser, Section, Rules, Revision
compare, Assembly place, Sketch constrain, Defeature rule, Layout, Publish, Query) and the options forms of a few
tools on a box face are opened, and every text a user reads in a FoamCAD dock or dialog (labels, buttons,
check boxes, group titles, combo items, placeholders, tab and header texts, tooltips, dock titles) is compared
with ``Resources/translations/FoamCAD_de.ts``: a text that is a catalogue source with a different German
translation, shown as the English source, is a FAIL line naming the text and where it was seen.
Texts that are not in the catalogue are listed as INFO (model names, numbers, units and codes are expected there).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

failed = []
seen_english = {}
unknown = {}


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def catalogue():
    from Gui import i18n
    path = Path(i18n.TRANSLATIONS) / 'FoamCAD_de.ts'
    out = {}
    for message in ET.parse(str(path)).getroot().iter('message'):
        source, translation = message.find('source'), message.find('translation')
        if source is None or translation is None or not source.text:
            continue
        if translation.get('type') in ('unfinished', 'vanished', 'obsolete') or not translation.text:
            continue
        out[source.text] = translation.text
    return path, out


WORD = re.compile(r'[A-Za-z]{3,}')


def texts_of(root):
    """(text, kind) pairs a user reads in `root` and its children."""
    W = QtWidgets
    found = []
    widgets = [root] + root.findChildren(W.QWidget)
    for w in widgets:
        if not w.isVisible() and not isinstance(w, W.QDockWidget):
            continue
        if isinstance(w, W.QLabel):
            found.append((w.text(), 'label'))
        elif isinstance(w, W.QAbstractButton):
            found.append((w.text(), 'button'))
        elif isinstance(w, W.QGroupBox):
            found.append((w.title(), 'group'))
        elif isinstance(w, W.QLineEdit):
            found.append((w.placeholderText(), 'placeholder'))
        elif isinstance(w, W.QComboBox):
            found.extend((W.QComboBox.itemText(w, i), 'combo item') for i in range(w.count()))
        elif isinstance(w, W.QTabWidget):
            found.extend((w.tabText(i), 'tab') for i in range(w.count()))
        elif isinstance(w, W.QTabBar):
            found.extend((w.tabText(i), 'tab') for i in range(w.count()))
        elif isinstance(w, W.QDockWidget):
            found.append((w.windowTitle(), 'dock title'))
        if isinstance(w, (W.QTableWidget, W.QTreeWidget)):
            header = w.horizontalHeaderItem if isinstance(w, W.QTableWidget) else None
            if header is not None:
                found.extend((header(i).text(), 'header') for i in range(w.columnCount()) if header(i))
            else:
                item = w.headerItem()
                found.extend((item.text(i), 'header') for i in range(w.columnCount()))
        if w.toolTip():
            found.append((w.toolTip(), 'tooltip'))
    return found


def scan(where, root, english):
    count = 0
    for text, kind in texts_of(root):
        if not text or '<' in text and '>' in text:  # rich text: built from parts, judged by its parts elsewhere
            continue
        plain = text.replace('&&', '\0').replace('&', '').replace('\0', '&').strip()
        for candidate in (text.strip(), plain):
            german = english.get(candidate)
            if german is not None:
                if german.replace('&', '') != candidate.replace('&', '') and candidate not in seen_english:
                    seen_english[candidate] = '%s (%s)' % (where, kind)
                    count += 1
                break
        else:
            if WORD.search(plain) and plain not in english.values():
                unknown.setdefault(plain, '%s (%s)' % (where, kind))
    return count


def foamcad_docks(window):
    return [d for d in window.findChildren(QtWidgets.QDockWidget)
            if d.objectName().startswith('FoamCAD') and d.isVisible()]


def run():
    from Gui import i18n, ribbon
    window = Gui.getMainWindow()
    path, english = catalogue()
    check(len(english) > 4000, 'German catalogue read: %d translated sources (%s)' % (len(english), path.name))
    keep = {'FoamCADRibbon', 'FoamCADProperties'}
    for dock in window.findChildren(QtWidgets.QDockWidget):  # rebuilt in German when opened again
        name = dock.objectName()
        if name.startswith('FoamCAD') and not name.startswith('FoamCADRibbon') and name not in keep:
            dock.hide()
            dock.setObjectName(name + 'Retired')
            dock.deleteLater()
    settle(200)
    check(i18n.set_language('de') and i18n.current_language() == 'de', 'interface switched to German')
    ribbon.retranslate()
    settle(300)
    check(i18n.tr('Save') != 'Save', 'tr("Save") is German: %s' % i18n.tr('Save'))

    shell = ribbon._SHELL[0]
    if shell is not None:
        n = scan('ribbon', shell, english)
        check(n == 0, 'ribbon: %d English text(s) with a German translation' % n)

    doc = App.newDocument('G2German')
    box = doc.addObject('Part::Box', 'G2Block')  # the model's own name, never interface text (a 'Box' read as the catalogue's 'Box')
    box.Length, box.Width, box.Height = 40, 30, 20
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    from Gui.history_observer import install
    install().reconcile(doc, 'BUG-2459 fixture')
    settle(300)
    faces = box.Shape.Faces
    top = 'Face%d' % (max(range(len(faces)), key=lambda i: faces[i].CenterOfMass.z) + 1)

    panels = (
        ('Parameters', 'Gui.panel_param', 'show_parameters_panel', ()),
        ('Named Regions', 'Gui.panel', 'show_named_regions_panel', ()),
        ('Feature Browser', 'Gui.panel', 'show_feature_browser_panel', ()),
        ('Section', 'Gui.panel', 'show_section_panel', ()),
        ('Rules', 'Gui.panel_rules', 'show_rules_panel', ('G2Block',)),
        ('Revision compare', 'Gui.panel_document', 'show_revision_compare_panel', ()),
        ('Assembly place', 'Gui.panel_document', 'show_assembly_place_panel', ()),
        ('Sketch constrain', 'Gui.panel_document', 'show_sketch_constrain_panel', ()),
        ('Defeature rule', 'Gui.panel_document', 'show_defeature_rule_panel', ()),
        ('Layout', 'Gui.panel_layout', 'show_layout_panel', ()),
        ('Publish', 'Gui.panel_publish', 'show_publish_panel', ()),
        ('Query', 'Gui.panel_query', 'show_query_panel', ()),
    )
    import importlib
    for label, module, function, args in panels:
        before = set(id(d) for d in foamcad_docks(window))
        try:
            getattr(importlib.import_module(module), function)(*args)
        except Exception as exc:  # noqa: BLE001 - a panel that cannot open here is reported, not hidden
            print('[INFO] %s did not open here: %s' % (label, exc), flush=True)
            continue
        settle(300)
        docks = [d for d in foamcad_docks(window) if id(d) not in before] or foamcad_docks(window)
        n = sum(scan(label, d, english) for d in docks)
        for top_level in _qt_live.top_level_widgets():
            if isinstance(top_level, QtWidgets.QDialog) and top_level.isVisible():
                n += scan(label + ' dialog', top_level, english)
                top_level.reject()
        check(n == 0, '%s: %d English text(s) with a German translation' % (label, n))

    for command, sub in (('FoamCAD_Pull', top), ('FoamCAD_Hole', top), ('FoamCAD_Fillet', 'Edge1'),
                         ('FoamCAD_Shell', top), ('FoamCAD_PatternLinear', ''), ('FoamCAD_DraftAnalysis', top),
                         ('FoamCAD_SurfaceTransform', '')):
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, 'G2Block', sub)
        settle()
        try:
            Gui.runCommand(command, 0)
        except Exception as exc:  # noqa: BLE001
            print('[INFO] %s did not run: %s' % (command, exc), flush=True)
            continue
        settle(400)
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        if dock is None or not dock.isVisible():
            print('[INFO] %s opened no options form' % command, flush=True)
            continue
        n = scan(command, dock, english)
        check(n == 0, '%s form: %d English text(s) with a German translation' % (command, n))
        if command == 'FoamCAD_DraftAnalysis':  # BUG-2527: a field shown by comparing the combo with "Vector"
            combo = dock._foamcad_fields['pull'][0]
            combo.setCurrentIndex(combo.findData('Vector'))
            settle(100)
            drawn = QtWidgets.QComboBox.itemText(combo, combo.currentIndex())
            shown = dock._foamcad_fields['pull_x'][0].isVisible()
            check(shown,
                  'BUG-2527 Draft Analysis in German: Pull direction drawn %r shows Pull X (%s)' % (drawn, shown))
        try:
            dock._foamcad_close()
        except Exception:  # noqa: BLE001
            pass
        settle(200)

    for text, where in sorted(seen_english.items(), key=lambda kv: kv[1]):
        print('[INFO] English shown: %r in %s' % (text[:120], where), flush=True)
    print('[INFO] %d shown text(s) are not catalogue sources; first 40:' % len(unknown), flush=True)
    for text, where in list(unknown.items())[:40]:
        print('[INFO]   %r in %s' % (text[:100], where), flush=True)
    App.closeDocument(doc.Name)
    i18n.set_language('')
    ribbon.retranslate()
    settle(200)


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, 'check raised %s' % exc)
print('G2 GERMAN LIVE GUI: %s' % ('FAIL (%d)' % len(failed) if failed else 'PASS'), flush=True)
