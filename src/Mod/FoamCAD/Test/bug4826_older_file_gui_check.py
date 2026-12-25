# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4826: a file of an older version, which holds 3D sketches beside the geometry of a moved Part, is opened.

Run with ``Distribution/gui_evidence.py --script Test/bug4826_older_file_gui_check.py``.

The sketch nothing is built on stands right as soon as the file is open; the one a solid is built on still agrees with
that solid, and the next recompute moves both. The Report view says so once for each. The document is neither marked
as changed nor in need of a recompute by being opened. A file saved by this version says and moves nothing.
"""
import os
import tempfile

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtTest, QtWidgets

from foamcad.cad import sketch3d

V = App.Vector
failed = []
RIGHT, WRONG, TOP = (100, 0, 10), (0, 0, 10), (10, 10, 10)


def check(ok, label, detail=''):
    print(('[PASS] ' if ok else '[FAIL] ') + label + ('' if ok else ' -- %s' % (detail,)), flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=300):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def ends(obj):
    return [tuple(round(c, 6) for c in v.Point) for v in obj.Shape.Vertexes]


def said(name):
    """The Report view's lines about 3D sketch *name*."""
    texts = {e.toPlainText() for kind in (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)
             for e in Gui.getMainWindow().findChildren(kind)}
    return max(([line for line in t.splitlines() if '3D sketch %s:' % name in line] for t in texts), key=len)


def run():
    path = os.path.join(tempfile.mkdtemp(prefix='c1_older_'), 'older.FCStd')
    doc = App.newDocument('Older')
    asm = doc.addObject('App::Part', 'Asm')
    asm.Placement.Base = V(100, 0, 0)
    inner = doc.addObject('Part::Box', 'Inner')
    asm.addObject(inner)
    top = doc.addObject('Part::Box', 'Top')
    doc.recompute()
    elements = [sketch3d.parse_element({'kind': 'line', 'points': [{'vertex': 'Inner.Vertex1'},
                                                                  {'vertex': 'Top.Vertex7'}]})]
    for name in ('Alone', 'Used'):
        obj = doc.addObject('Part::FeaturePython', name)
        sketch3d.Sketch3DFeature.setup(obj, elements, [(inner, ('Vertex1',)), (top, ('Vertex7',))])
        obj.ViewObject.Proxy = 0
    wall = doc.addObject('Part::Extrusion', 'Wall')
    wall.Base, wall.DirMode, wall.Dir = doc.Used, 'Custom', V(0, 0, 1)
    wall.LengthFwd = 30
    doc.recompute()
    check(ends(doc.Alone) == [RIGHT, TOP], 'the sketches are made on the geometry as it stands', ends(doc.Alone))
    good = path.replace('older', 'newer')
    doc.saveAs(good)
    for name in ('Alone', 'Used'):  # what an older version saved
        obj = doc.getObject(name)
        obj.Shape = Part.makeLine(V(*WRONG), V(*TOP))
        obj.Frames = ''
    wall.Shape = Part.makeLine(V(*WRONG), V(*TOP)).extrude(V(0, 0, 30))
    for obj in doc.Objects:
        obj.purgeTouched()
    doc.saveAs(path)
    App.closeDocument(doc.Name)
    settle()

    doc = App.openDocument(path)
    settle(800)
    try:
        gui = Gui.getDocument(doc.Name)
        check(ends(doc.Alone) == [RIGHT, TOP], 'opened: the sketch nothing is built on stands right', ends(doc.Alone))
        drawn = doc.Alone.ViewObject.getBoundingBox()
        check(abs(drawn.XMax - 100) < 0.5 and abs(drawn.XMin - 10) < 0.5, 'and is drawn there', drawn)
        check(ends(doc.Used) == [WRONG, TOP] and abs(doc.Wall.Shape.BoundBox.XMax - 10) < 1e-6,
              'opened: the sketch a wall is built on still agrees with the wall', ends(doc.Used))
        check(not gui.Modified and not doc.isTouched(), 'opening marked nothing as changed',
              (gui.Modified, [o.Name for o in doc.Objects if 'Touched' in o.State]))
        check(len(said('Alone')) == 1 and 'now stands' in said('Alone')[0], 'the Report view says it of the first',
              said('Alone'))
        check(len(said('Used')) == 1 and 'next recompute' in said('Used')[0] and 'Wall' in said('Used')[0],
              'and warns of the second, naming the wall', said('Used'))
        doc.recompute()
        settle()
        check(ends(doc.Alone) == [RIGHT, TOP] and ends(doc.Used) == [RIGHT, TOP]
              and abs(doc.Wall.Shape.BoundBox.XMax - 100) < 1e-6, 'recomputed: all stand right, the wall too',
              (ends(doc.Alone), ends(doc.Used), doc.Wall.Shape.BoundBox))
        doc.save()
        App.closeDocument(doc.Name)
        for again in (path, good):
            doc = App.openDocument(again)
            settle(500)
            check(ends(doc.Used) == [RIGHT, TOP] and not Gui.getDocument(doc.Name).Modified
                  and len(said('Used')) <= 1 and len(said('Alone')) <= 1,
                  '%s: a file saved by this version says and moves nothing' % os.path.basename(again),
                  (ends(doc.Used), said('Used')))
            if again == path:
                App.closeDocument(doc.Name)
    finally:
        App.closeDocument(doc.Name)
        settle()
    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
