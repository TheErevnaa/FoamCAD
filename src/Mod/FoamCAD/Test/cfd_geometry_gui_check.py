# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-8 in the live GUI: the CFD Geometry panel writes the per-region set.

Run with ``Distribution/gui_evidence.py --script Test/cfd_geometry_gui_check.py``.

Fixture: a 100 x 40 x 20 mm box duct (Part::Box: Face1 x=0, Face2 x=100, Face3..6 the walls) named Inlet,
Outlet, Walls (+ a fluid volume). Closed forms: inlet = outlet = 800 mm2, walls = 12000 mm2.

1. The ribbon has the CFD Geometry... entry and FoamCAD_PublishCfdGeometry is a registered command.
2. The panel opens with the region checklist (3 regions, all ticked), folder row, and the options
   preset / format / units / deviation / combined.
3. Choosing the per_patch preset sets ascii / mm; unticking Outlet and pressing Enter in a field asks once (D5:
   choices only, nothing typed) and writes nothing; the second Enter writes inlet.stl, walls.stl, combined.stl and
   cfd_geometry.json with the closed-form areas, closes the panel and leaves the model alone.
4. Esc closes the panel and writes nothing.
5. Refusals stay in the panel: nothing ticked; and (second document) an unnamed face, located by name.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import json
import math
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
    Gui.updateGui()


def close(a, b, rel=1e-6):
    return abs(a - b) <= max(1e-9, rel * abs(b))


def tri_area(t):
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = t
    u, v = (bx - ax, by - ay, bz - az), (cx - ax, cy - ay, cz - az)
    c = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    return 0.5 * math.sqrt(sum(x * x for x in c))


def solids(path):
    out, name, verts = {}, None, []
    for line in Path(path).read_text(encoding='ascii').splitlines():
        w = line.split()
        if w[:1] == ['solid']:
            name = w[1]
            out[name] = []
        elif w[:1] == ['vertex']:
            verts.append(tuple(float(x) for x in w[1:4]))
            if len(verts) == 3:
                out[name].append(tuple(verts))
                verts = []
    return out


def run():
    from Gui import commands

    window = Gui.getMainWindow()

    def option_dock():
        return window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')

    def build(name, regions):
        doc = App.newDocument(name)
        box = doc.addObject('Part::Box', 'Duct')
        box.Length, box.Width, box.Height = 100.0, 40.0, 20.0
        doc.recompute()
        for display, role, faces in regions:
            r = _settled(commands.invoke('SEM.SURFACE.CREATE', name=display, role=role,
                                members=['Duct.Face%d' % i for i in faces]))
            check(r is not None and r.succeeded, 'fixture: surface %s named' % display)
        r = _settled(commands.invoke('SEM.VOLUME.CREATE', name='Air', role='fluid_volume', members=['Duct']))
        check(r is not None and r.succeeded, 'fixture: fluid volume named')
        return doc

    def open_panel():
        Gui.runCommand('FoamCAD_PublishCfdGeometry')
        settle()
        return option_dock()

    def folder_edit():
        return window.findChild(QtWidgets.QLineEdit, 'FoamCADCfdGeometryFolder')

    def region_list():
        return window.findChild(QtWidgets.QListWidget, 'FoamCADCfdGeometryRegions')

    # 1. Ribbon + command.
    button = window.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_FoamCAD_PublishCfdGeometry')
    check(button is not None, 'CFD Geometry... is a button in the Publish ribbon')
    check(Gui.listCommands().count('FoamCAD_PublishCfdGeometry') == 1, 'FoamCAD_PublishCfdGeometry is registered')

    doc = build('CfdGeo', [('Inlet', 'inlet', [1]), ('Outlet', 'outlet', [2]), ('Walls', 'wall', [3, 4, 5, 6])])

    # 2. The panel.
    dock = open_panel()
    check(dock is not None, 'the CFD Geometry panel opens')
    if dock is None:
        return
    listing = region_list()
    check(listing is not None and listing.count() == 3, 'region checklist has 3 regions (%s)'
          % (listing.count() if listing else None))
    check(all(listing.item(i).checkState() == QtCore.Qt.Checked for i in range(listing.count())),
          'every region starts ticked')
    check({'preset', 'format', 'units', 'deviation_mm', 'combined'} <= set(dock._foamcad_fields),
          'options: preset, format, units, deviation, combined (%s)' % sorted(dock._foamcad_fields))
    check(folder_edit() is not None, 'the output folder row is there')
    check(dock._foamcad_fields['units'][0].currentText() == 'm', 'default preset openfoam_snappy shows units m')

    # 3. per_patch, untick Outlet, Enter.
    out = Path(tempfile.mkdtemp(prefix='foamcad_cfdgui_'))
    dock._foamcad_fields['preset'][0].setCurrentText('per_patch')
    settle()
    check((dock._foamcad_fields['format'][0].currentText(), dock._foamcad_fields['units'][0].currentText())
          == ('ascii', 'mm'), 'preset per_patch sets ascii / mm')
    for i in range(listing.count()):
        if listing.item(i).data(QtCore.Qt.UserRole) == 'outlet':
            listing.item(i).setCheckState(QtCore.Qt.Unchecked)
    folder_edit().setText(str(out))
    objects, undo = len(doc.Objects), doc.UndoCount
    field = dock._foamcad_fields['format'][0]
    field.setFocus()
    settle()
    QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
    settle()
    target = dock.findChild(QtWidgets.QLabel, 'FoamCADOptionsTarget')
    hint = target.text() if target is not None else ''
    check(option_dock() is not None and dock.isVisible() and not any(out.iterdir()) and 'press Enter again' in hint,
          'the first Enter asks and writes nothing (%r)' % hint[:120])
    QtTest.QTest.keyClick(QtWidgets.QApplication.focusWidget() or field, QtCore.Qt.Key_Return)
    for _ in range(20):
        settle()
        QtTest.QTest.qWait(50)
    names = sorted(p.name for p in out.iterdir())
    check(names == ['cfd_geometry.json', 'combined.stl', 'inlet.stl', 'walls.stl'],
          'the second Enter wrote inlet, walls, combined and the manifest, not outlet (%s)' % names)
    if 'inlet.stl' in names and 'walls.stl' in names:
        inlet = sum(tri_area(t) for t in solids(out / 'inlet.stl')['inlet'])
        walls = sum(tri_area(t) for t in solids(out / 'walls.stl')['walls'])
        check(close(inlet, 800.0), 'inlet area read back from disk = %.6f (800)' % inlet)
        check(close(walls, 12000.0), 'walls area read back from disk = %.6f (12000)' % walls)
        manifest = json.loads((out / 'cfd_geometry.json').read_text(encoding='utf-8'))
        check(sorted(manifest['regions']) == ['inlet', 'walls'] and manifest['excluded_regions'] == ['outlet'],
              'manifest lists inlet and walls and names outlet as excluded')
        check(manifest['regions']['walls']['face_count'] == 4 and manifest['regions']['walls']['triangle_count'] == 8,
              'manifest: walls = 4 faces, 8 triangles')
    left = option_dock()
    print('[INFO] after Enter: dock=%r visible=%r status=%r' % (
        left, left.isVisible() if left else None,
        left._foamcad_status.text() if left is not None and getattr(left, '_foamcad_status', None) else None), flush=True)
    check(left is None or not left.isVisible(), 'the second Enter closes the panel')
    check(len(doc.Objects) == objects, 'the model is untouched (%d objects)' % len(doc.Objects))
    print('[INFO] undo count %d -> %d (an export changes no model object)' % (undo, doc.UndoCount), flush=True)

    # 4. Esc.
    out2 = Path(tempfile.mkdtemp(prefix='foamcad_cfdgui_'))
    dock = open_panel()
    folder_edit().setText(str(out2))
    field = dock._foamcad_fields['format'][0]
    field.setFocus()
    settle()
    QtTest.QTest.keyClick(field, QtCore.Qt.Key_Escape)
    settle()
    check(option_dock() is None or not option_dock().isVisible(), 'Esc closes the panel')
    check(not any(out2.iterdir()), 'Esc wrote nothing')

    # 5. Refusals stay in the panel.
    dock = open_panel()
    listing = region_list()
    for i in range(listing.count()):
        listing.item(i).setCheckState(QtCore.Qt.Unchecked)
    out3 = Path(tempfile.mkdtemp(prefix='foamcad_cfdgui_'))
    folder_edit().setText(str(out3))
    dock._foamcad_apply()
    wait_idle()
    for _ in range(10):
        settle()
        QtTest.QTest.qWait(50)
    status = dock._foamcad_status.text() if getattr(dock, '_foamcad_status', None) is not None else ''
    check(option_dock() is not None and option_dock().isVisible(), 'nothing ticked: the panel stays open')
    check('tick' in status.lower(), 'nothing ticked: status says so (%r)' % status[:100])
    check(not any(out3.iterdir()), 'nothing ticked: nothing written')
    option_dock()._foamcad_close()
    settle()
    App.closeDocument(doc.Name)

    doc2 = build('CfdGeoPartial', [('Inlet', 'inlet', [1]), ('Walls', 'wall', [3, 4, 5, 6])])
    dock = open_panel()
    out4 = Path(tempfile.mkdtemp(prefix='foamcad_cfdgui_'))
    folder_edit().setText(str(out4))
    dock._foamcad_apply()
    wait_idle()
    for _ in range(10):
        settle()
        QtTest.QTest.qWait(50)
    status = dock._foamcad_status.text() if getattr(dock, '_foamcad_status', None) is not None else ''
    check(option_dock() is not None and option_dock().isVisible(), 'unnamed face: the panel stays open')
    check('Duct.Face2' in status, 'unnamed face is located in the status line (%r)' % status[:160])
    check(not any(out4.iterdir()), 'unnamed face: nothing written')
    if option_dock() is not None:
        option_dock()._foamcad_close()
    App.closeDocument(doc2.Name)


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    failed.append('raised %r' % exc)
finally:
    print('CFD GEOMETRY GUI CHECK: %s' % ('FAILED: %s' % failed if failed else 'PASSED'), flush=True)
if failed:
    raise RuntimeError('cfd geometry GUI check failed: %s' % failed)
