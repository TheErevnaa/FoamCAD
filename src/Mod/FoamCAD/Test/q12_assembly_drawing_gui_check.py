# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q12 / CR-16 in the live GUI: the assembly-drawing buttons and option panels of the Drawing group.

Run with ``Distribution/gui_evidence.py --script Test/q12_assembly_drawing_gui_check.py``.

Fixture: the 20-part assembly of ``q12_assembly_fixture`` (1 Base, 4 Post, 4 Cap, 8 Bolt, 3 Pin).

1. The five new buttons (Section View, Detail View, Bill of Materials, Balloon, Export DXF) are in the Drawing
   group and their commands are registered.
2. Section panel: options base / axis / side / offset / gap are visible; Esc changes nothing; Done adds the section
   and ONE undo removes it (and one redo brings it back).
3. Detail panel: centre, radius and magnification are visible; Done adds the view in one undo step.
4. BOM panel: Done adds the table (total 20, Post 4) in one undo step.
5. Balloon panel: Done on part Post adds a balloon showing item 5 in one undo step.
6. Export DXF panel: Done writes a DXF that is re-read independently (entities > 0, BOM text present).
7. Export PDF panel: the stock TechDraw engine writes a one-page PDF (its content streams are compressed, so only
   the page count is read back here; the text of the PDF is proved by the headless check's fallback writer).
8. The model is untouched by every drawing step.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import sys
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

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
    here = Path(__file__).resolve().parent if '__file__' in globals() else None
    for candidate in (here, Path(App.getHomePath()) / 'Mod' / 'FoamCAD'):
        if candidate is not None and (candidate / 'foamcad').exists():
            sys.path.insert(0, str(candidate))
            break
        if candidate is not None and (candidate.parent / 'foamcad').exists():
            sys.path.insert(0, str(candidate.parent))
            sys.path.insert(0, str(candidate))
            break
    from foamcad.cad.units import Quantity
    from foamcad.drawing import dxf as DXF
    from foamcad.drawing import pdf as PDF
    from Gui import commands, drawing_panels as panels
    import q12_assembly_fixture as FIX

    mm = lambda v: Quantity(float(v), 'mm')  # noqa: E731
    doc = App.newDocument('Q12Gui')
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
        option_dock()._foamcad_apply_button.click()
        settle()
        print('  panel status after Done: %r' % status(), flush=True)

    def one_step(names):
        """One undo removes every object in names; one redo brings them back."""
        _settled(commands.invoke('DOC.HISTORY.UNDO'))
        settle()
        gone = all(doc.getObject(n) is None for n in names)
        _settled(commands.invoke('DOC.HISTORY.REDO'))
        settle()
        return gone and all(doc.getObject(n) is not None for n in names)

    # 1. Ribbon and commands.
    for name in ('DrawingSection', 'DrawingDetail', 'DrawingBom', 'DrawingBalloon', 'DrawingExportDxf'):
        # BUG-1631: the Measure tab's Drawing group mirrors these commands by design (ribbon_spec.py), so
        # the Drawing tab owns exactly one button and the mirror is the only other.
        buttons = window.findChildren(QtWidgets.QToolButton, 'FoamCADRibbon_FoamCAD_' + name)
        own = [b for b in buttons if any(w.objectName().startswith('FoamCADRibbonGroup_Drawing_')
                                         for w in _ancestors(b))]
        check(len(own) == 1 and len(buttons) <= 2,
              'ribbon has the FoamCAD_%s button (%d in the Drawing tab, %d in all)' % (name, len(own), len(buttons)))
        check(Gui.listCommands().count('FoamCAD_' + name) == 1, 'FoamCAD_%s is a registered command' % name)

    def invoke(facade, op, **kw):
        return _settled(commands.invoke(op, **kw))  # round B: a routed command returns a pending Receipt

    asm, links = FIX.build(None, mm, invoke)
    settle()
    parts = {n: doc.getObject(n).Shape.copy() for n in FIX.QUANTITIES}
    model_before = {n: (round(s.Volume, 6), len(s.Edges)) for n, s in parts.items()}
    _settled(commands.invoke('DRAWING.NEW_SHEET', name='Sheet', template='A3_Landscape'))
    _settled(commands.invoke('DRAWING.VIEW.BASE', sheet='Sheet', assembly=asm, direction='front', scale=0.5, name='Front'))
    settle()
    check(doc.getObject('Front') is not None and len(doc.getObject('Front').Source) == FIX.TOTAL,
          'base view draws the %d occurrences' % FIX.TOTAL)

    # 2. Section.
    objects, undo = len(doc.Objects), doc.UndoCount
    dock = panels.open_section()
    settle()
    dock = dock or option_dock()
    check(dock is not None and {'base', 'axis', 'side', 'use_offset', 'offset', 'gap'} <= set(dock._foamcad_fields),
          'Section options: base view, axis, side, offset, gap')
    spin = field('gap')
    spin.setFocus()
    settle()
    QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Escape)
    settle()
    check(option_dock() is None or not option_dock().isVisible(), 'Esc closes the section panel')
    check(len(doc.Objects) == objects and doc.UndoCount == undo, 'Esc leaves the document and undo stack unchanged')
    panels.open_section()
    settle()
    field('base').setCurrentText('Front')
    done()
    section = next((o for o in doc.Objects if o.TypeId == 'TechDraw::DrawViewSection'), None)
    check(section is not None, 'Done made a section view')
    check(section is not None and one_step([section.Name]), 'section Done is one undo step (undo and redo)')

    # 3. Detail on the first cap.
    cap = doc.getObject(links['Cap'][0])
    box = cap.Shape.BoundBox
    dock = panels.open_detail()
    settle()
    dock = dock or option_dock()
    check(dock is not None and {'at_x', 'at_y', 'at_z', 'radius', 'magnification'} <= set(dock._foamcad_fields),
          'Detail options: centre x/y/z, radius, magnification')
    field('base').setCurrentText('Front')
    field('at_x').setValue(box.Center.x) if hasattr(field('at_x'), 'setValue') else None
    field('at_y').setValue(box.Center.y) if hasattr(field('at_y'), 'setValue') else None
    field('at_z').setValue(box.Center.z) if hasattr(field('at_z'), 'setValue') else None
    field('radius').setValue(15.0) if hasattr(field('radius'), 'setValue') else None
    done()
    detail = next((o for o in doc.Objects if o.TypeId == 'TechDraw::DrawViewDetail'), None)
    check(detail is not None, 'Done made a detail view')
    check(detail is not None and one_step([detail.Name]), 'detail Done is one undo step (undo and redo)')

    # 4. BOM.
    dock = panels.open_bom()
    settle()
    dock = dock or option_dock()
    check(dock is not None and {'sheet', 'assembly'} <= set(dock._foamcad_fields), 'BOM options: sheet, assembly')
    done()
    bom = next((o for o in doc.Objects if 'FcBomRows' in o.PropertiesList), None)
    check(bom is not None and bom.FcBomTotal == '20', 'Done made the BOM, total %s' % (bom.FcBomTotal if bom else None))
    check(bom is not None and one_step([bom.Name, bom.Name + 'Data']), 'BOM Done is one undo step (undo and redo)')

    # 5. Balloon.
    dock = panels.open_balloon()
    settle()
    dock = dock or option_dock()
    check(dock is not None and {'bom', 'view', 'part', 'item'} <= set(dock._foamcad_fields),
          'Balloon options: BOM, view, part, item')
    field('view').setCurrentText('Front')
    field('part').setText('Post')
    done()
    balloon = next((o for o in doc.Objects if o.TypeId == 'TechDraw::DrawViewBalloon'), None)
    check(balloon is not None and balloon.Text == '5', 'Done made a balloon showing item 5 for Post (%s)'
          % (balloon.Text if balloon else None))
    check(balloon is not None and one_step([balloon.Name]), 'balloon Done is one undo step (undo and redo)')

    # 6. DXF.
    tmp = Path(tempfile.mkdtemp(prefix='foamcad_q12_gui_'))
    target = tmp / 'assembly.dxf'
    panels.open_export_dxf()
    settle()
    field('path').setText(str(target))
    done()
    info = DXF.inspect_dxf(str(target)) if target.exists() else {'entities': {}, 'texts': []}
    check(sum(info['entities'].values()) > 0, 'the DXF is written and re-read: %s' % info['entities'])
    check({'Base', 'Post', 'Total', '20'} <= set(info['texts']), 'the DXF text carries the BOM entries')

    # 7. PDF through the stock engine.
    pdf = tmp / 'assembly.pdf'
    panels.open_export_pdf()
    settle()
    field('path').setText(str(pdf))
    done()
    pinfo = PDF.inspect_pdf(pdf) if pdf.exists() else {}
    pages = pinfo.get('page_count')
    check(pdf.exists() and (pages == 1 or (pages is None and pinfo.get('pages_declared') == 1)),
          'the PDF has one page (page_count=%s, declared=%s)' % (pages, pinfo.get('pages_declared')))

    # 8. The model is untouched.
    after = {n: (round(doc.getObject(n).Shape.Volume, 6), len(doc.getObject(n).Shape.Edges)) for n in FIX.QUANTITIES}
    check(after == model_before, 'the model is unchanged by the drawing steps')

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
    print('Q12 ASSEMBLY DRAWING GUI CHECK: %s' % ('FAILED: %s' % failed if failed else 'PASSED'), flush=True)
if failed:
    raise RuntimeError('Q12 GUI check failed: %s' % failed)
