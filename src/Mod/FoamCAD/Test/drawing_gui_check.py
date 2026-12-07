# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-1/2/3/5 in the live GUI: the Drawing ribbon group and its option panels.

Run with ``Distribution/gui_evidence.py --script Test/drawing_gui_check.py``.

Fixture: a 100 x 50 x 20 mm plate with a 10 mm through hole.  Expected numbers are the fixture's own.

1. The five Drawing buttons are in the Measure tab and their commands are registered.
2. New Drawing Sheet panel: Esc changes nothing; Done adds a sheet in ONE undo step; undo removes it.
3. Base View panel (options: sheet, view, scale, hidden lines): Done adds one view in one undo step.
4. Projected View panel: Done adds the right-hand view in one undo step.
5. Drawing Dimension panel with an edge typed in: Done adds a dimension reading 100 in one undo step.
6. Export PDF panel: Done writes a non-empty one-page PDF through the stock TechDraw engine
   (GUI-only) -- or the vector fallback -- in one command; the file is read back for its page count.
7. The model is untouched by every drawing step (volume, edge count).
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import sys
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle():
    QtWidgets.QApplication.processEvents()
    wait_idle()
    Gui.updateGui()


def _ancestors(widget):
    while widget is not None:
        yield widget
        widget = widget.parentWidget()


def run():
    for candidate in (Path(__file__).resolve().parent if '__file__' in globals() else None,
                      Path(App.getHomePath()) / 'Mod' / 'FoamCAD'):
        if candidate is not None and (candidate / 'foamcad').exists():
            sys.path.insert(0, str(candidate))
            break
    from foamcad.cad.units import Quantity
    from foamcad.drawing import pdf as PDF
    from Gui import commands, drawing_panels as panels

    mm = lambda v: Quantity(float(v), 'mm')  # noqa: E731
    doc = App.newDocument('DrawingGui')
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    window = Gui.getMainWindow()
    settle()

    def option_dock():
        return window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')

    def field(name):
        return option_dock()._foamcad_fields[name][0]

    def status():
        label = window.findChild(QtWidgets.QLabel, 'FoamCADOptionsStatus')
        return label.text() if label is not None else None

    def done():
        print('  panel status before Done: %r' % status(), flush=True)
        option_dock()._foamcad_apply_button.click()
        settle()
        print('  panel status after Done: %r' % status(), flush=True)

    # 1. Ribbon and commands.
    names = ['DrawingNewSheet', 'DrawingBaseView', 'DrawingProjectedView', 'DrawingDimension', 'DrawingExportPdf']
    for name in names:
        # BUG-1631: the Measure tab's Drawing group mirrors these commands by design (ribbon_spec.py), so
        # the Drawing tab owns exactly one button and the mirror is the only other.
        buttons = window.findChildren(QtWidgets.QToolButton, 'FoamCADRibbon_FoamCAD_' + name)
        own = [b for b in buttons if any(w.objectName().startswith('FoamCADRibbonGroup_Drawing_')
                                         for w in _ancestors(b))]
        check(len(own) == 1 and len(buttons) <= 2,
              'ribbon has the FoamCAD_%s button (%d in the Drawing tab, %d in all)' % (name, len(own), len(buttons)))
        check(Gui.listCommands().count('FoamCAD_' + name) == 1, 'FoamCAD_%s is a registered command' % name)

    _settled(commands.invoke('CAD.PRIMITIVE.CREATE', kind='box', name='Plate', length=mm(100), width=mm(50), height=mm(20)))
    _settled(commands.invoke('CAD.HOLE', base='Plate', face='Face6', position=[mm(50), mm(25), mm(20)], diameter=mm(10),
                    end_condition='through_all', name='Drilled'))
    settle()
    drilled = doc.getObject('Drilled')
    model_before = (round(drilled.Shape.Volume, 6), len(drilled.Shape.Edges))

    # 2. New sheet: Esc, then Done.
    undo = doc.UndoCount
    objects = len(doc.Objects)
    dock = panels.open_new_sheet()
    settle()
    dock = dock or option_dock()
    check(dock is not None and {'template', 'projection', 'name'} <= set(dock._foamcad_fields),
          'New Drawing Sheet options: template, projection, name')
    spin = field('name')
    spin.setFocus()
    settle()
    QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Escape)
    settle()
    check(option_dock() is None or not option_dock().isVisible(), 'Esc closes the sheet panel')
    check(len(doc.Objects) == objects and doc.UndoCount == undo, 'Esc leaves the document and undo stack unchanged')
    panels.open_new_sheet()
    settle()
    field('name').setText('Sheet')
    done()
    sheet = doc.getObject('Sheet')
    check(sheet is not None and sheet.TypeId == 'TechDraw::DrawPage', 'Done made a drawing sheet')
    check(doc.UndoCount == undo + 1, 'sheet Done is one undo step (%d -> %d)' % (undo, doc.UndoCount))
    result = _settled(commands.invoke('DOC.HISTORY.UNDO'))
    settle()
    check(result is not None and result.succeeded and doc.getObject('Sheet') is None, 'undo removes the sheet')
    _settled(commands.invoke('DRAWING.NEW_SHEET', name='Sheet', template='A3_Landscape'))
    settle()

    # 3. Base view.
    undo = doc.UndoCount
    dock = panels.open_base_view()
    settle()
    dock = dock or option_dock()
    check(dock is not None and {'sheet', 'direction', 'scale', 'hidden_lines'} <= set(dock._foamcad_fields),
          'Base View options: sheet, view, scale, hidden lines')
    done()
    print('  panel status after Done: %r' % status(), flush=True)
    front = next((o for o in doc.Objects if o.TypeId == 'TechDraw::DrawViewPart'), None)
    check(front is not None, 'Done made a base view')
    check(doc.UndoCount == undo + 1, 'base view Done is one undo step (%d -> %d)' % (undo, doc.UndoCount))

    # 4. Projected view.
    undo = doc.UndoCount
    views = len([o for o in doc.Objects if o.TypeId == 'TechDraw::DrawViewPart'])
    dock = panels.open_projected_view()
    settle()
    check(dock is not None or option_dock() is not None, 'Projected View panel opens')
    done()
    check(len([o for o in doc.Objects if o.TypeId == 'TechDraw::DrawViewPart']) == views + 1,
          'Done added the projected view')
    check(doc.UndoCount == undo + 1, 'projected view Done is one undo step (%d -> %d)' % (undo, doc.UndoCount))

    # 5. Dimension of the 100 mm edge.
    edge = None
    for index, e in enumerate(drilled.Shape.Edges, start=1):
        if type(e.Curve).__name__ == 'Line' and abs(e.Length - 100) < 1e-6:
            mid = e.valueAt((e.FirstParameter + e.LastParameter) / 2.0)
            if abs(mid.y) < 1e-6 and abs(mid.z) < 1e-6:
                edge = 'Edge%d' % index
                break
    undo = doc.UndoCount
    dock = panels.open_dimension()
    settle()
    dock = dock or option_dock()
    field('view').setCurrentText(front.Name) if hasattr(field('view'), 'setCurrentText') else None
    field('edge').setText('Drilled.%s' % edge)
    done()
    dims = [o for o in doc.Objects if o.TypeId == 'TechDraw::DrawViewDimension']
    check(len(dims) == 1, 'Done made one dimension (%s)' % [d.Name for d in dims])
    check(dims and abs(dims[0].getRawValue() - 100.0) < 1e-6, 'the dimension reads 100 (%s)' % (dims[0].getRawValue() if dims else None))
    check(doc.UndoCount == undo + 1, 'dimension Done is one undo step (%d -> %d)' % (undo, doc.UndoCount))

    # 6. PDF.
    target = Path(tempfile.mkdtemp(prefix='foamcad_drawing_gui_')) / 'plate.pdf'
    undo = doc.UndoCount
    panels.open_export_pdf()
    settle()
    field('path').setText(str(target))
    done()
    size = target.stat().st_size if target.exists() else 0
    info = PDF.inspect_pdf(target) if size else {}
    check(size > 0 and info.get('header', '').startswith('%PDF-'), 'the PDF is written and non-empty (%d bytes)' % size)
    pages = info.get('page_count')
    check(pages == 1 or (pages is None and info.get('pages_declared') == 1),
          'the PDF has one page (page_count=%s, declared=%s)' % (pages, info.get('pages_declared')))

    again = _settled(commands.invoke('DRAWING.EXPORT.PDF', sheet='Sheet', path=str(target), overwrite=True))
    engine = next((a.payload.get('engine') for a in again.artifacts if a.kind == 'drawing_pdf'), None)
    check(again.succeeded and engine in ('techdraw_gui', 'foamcad_vector'),
          'the GUI export engine is reported (%s; warnings %s)' % (engine, list(again.warnings)))
    info2 = PDF.inspect_pdf(target)
    check(info2.get('bytes', 0) > 0 and (info2.get('page_count') == 1 or info2.get('pages_declared') == 1),
          're-export is still one page (%s)' % ({k: info2.get(k) for k in ('bytes', 'page_count', 'pages_declared')},))

    # 7. The model is untouched.
    drilled = doc.getObject('Drilled')
    check((round(drilled.Shape.Volume, 6), len(drilled.Shape.Edges)) == model_before,
          'the model is unchanged by the drawing steps (%s)' % (model_before,))

    if option_dock() is not None:
        option_dock()._foamcad_close()
    App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    failed.append('raised %r' % exc)
finally:
    print('DRAWING GUI CHECK: %s' % ('FAILED: %s' % failed if failed else 'PASSED'), flush=True)
if failed:
    raise RuntimeError('drawing GUI check failed: %s' % failed)
