# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-24 diagnostic: why does DOC.EXPORT.STEP roll back a valid thickened solid inside the GUI process?

Route: facade through Gui.commands.invoke inside the live GUI (the same entry the Export panel uses). Controls:
a plain box, the same box via a Part::Feature, then the thickened solid (built by the same ops as the journey).
Run with Distribution/gui_evidence.py --script Test/w4_n924_export_diag_gui_check.py
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import math
import os
import sys
import tempfile
from pathlib import Path


def main():
    import FoamApp as App
    import Part
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke
    from foamcad.facade import Quantity
    V = App.Vector
    mm = lambda v: Quantity(float(v), 'mm')  # noqa: E731
    passed = failed = 0

    def check(ok, label):
        nonlocal passed, failed
        passed += int(bool(ok))
        failed += int(not ok)
        print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)

    doc = App.newDocument('ExportDiag')
    App.setActiveDocument(doc.Name)
    out = Path(tempfile.mkdtemp(prefix='w4n924diag_'))

    def export(label, **kw):
        path = str(out / (label + '.step'))
        r = _settled(invoke('DOC.EXPORT.STEP', path=path, overwrite=True, **kw))
        ok = bool(r is not None and r.succeeded and os.path.exists(path))
        print('  EXPORT %s -> %s | %s' % (label, ok, (getattr(r, 'message', '') or '')[:260]), flush=True)
        return ok

    box = doc.addObject('Part::Feature', 'Box')
    box.Shape = Part.makeBox(10, 10, 10)
    doc.recompute()
    check(export('box_plain'), 'a plain box exports from the GUI process')

    def z(x, y):
        return 20.0 * math.sin(x / 50.0) * math.cos(y / 40.0)
    names = []
    for y in (0, 40, 80):
        n = 'S%d' % y
        invoke('CAD.CURVE.CREATE', kind='spline', name=n, points=[[mm(100.0 * k / 10), mm(y), mm(z(100.0 * k / 10, y))] for k in range(11)])
        names.append(n)
    gnames = []
    for x in (0, 50, 100):
        n = 'G%d' % x
        invoke('CAD.CURVE.CREATE', kind='spline', name=n, points=[[mm(x), mm(80.0 * k / 10), mm(z(x, 80.0 * k / 10))] for k in range(11)])
        gnames.append(n)
    r = _settled(invoke('CAD.LOFT', name='Skin', sections=names, guides=gnames))
    check(r.succeeded, 'guided skin built in the GUI process')
    r = _settled(invoke('CAD.SURFACE.THICKEN', name='Thick', source='Skin', thickness=mm(2), side='normal'))
    thick = doc.getObject('Thick')
    check(r.succeeded and thick is not None and len(thick.Shape.Solids) == 1, 'thickened solid built (volume %.1f)' % (thick.Shape.Volume if thick else -1))
    print('  Thick type %s, shape type %s, valid %s' % (thick.TypeId, thick.Shape.ShapeType, thick.Shape.isValid()), flush=True)
    a = export('thick_default')
    b = export('thick_objects', objects=['Thick'])
    # control: copy the thickened solid into a plain Part::Feature
    copy = doc.addObject('Part::Feature', 'ThickCopy')
    copy.Shape = thick.Shape.copy()
    doc.recompute()
    c = export('thick_copy_objects', objects=['ThickCopy'])
    print('RESULT default=%s objects=%s plaincopy=%s' % (a, b, c), flush=True)
    # separate the writer from the reader: stock writers, then the stock reader, all inside the GUI process
    import Import
    for label, writer in (('Part.export', lambda p: Part.export([copy], p)),
                          ('Import.export legacy', lambda p: Import.export([copy], p)),
                          ('Import.export xcaf', lambda p: Import.export([copy], p, legacy=False)),
                          ('Import.export xcaf hidden', lambda p: Import.export([copy], p, exportHidden=True, legacy=False)),
                          ('Part Shape.exportStep', lambda p: copy.Shape.exportStep(p))):
        path = str(out / (label.replace(' ', '_').replace('.', '_') + '.step'))
        try:
            writer(path)
            back = Part.read(path)
            print('  WRITER %s: file %d bytes, read back %s solids %d volume %.1f valid %s (model %.1f)'
                  % (label, os.path.getsize(path), back.ShapeType, len(back.Solids), back.Volume, back.isValid(), copy.Shape.Volume), flush=True)
            text = open(path, encoding='utf8', errors='replace').read()
            print('    ADVANCED_FACE %d MANIFOLD_SOLID_BREP %d SHELL_BASED %d' % (text.count('ADVANCED_FACE('), text.count('MANIFOLD_SOLID_BREP('), text.count('SHELL_BASED_SURFACE_MODEL(')), flush=True)
        except Exception as exc:  # noqa: BLE001
            print('  WRITER %s raised %r' % (label, exc), flush=True)
    print('  read.precision.val %s, write.precision.val %s' % (Part.getStaticValue('read.precision.val') if hasattr(Part, 'getStaticValue') else '?', Part.getStaticValue('write.precision.val') if hasattr(Part, 'getStaticValue') else '?'), flush=True)
    check(a and b and c, 'every thickened-solid export variant writes a file')
    try:
        App.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001
        pass
    print('N9-24 EXPORT DIAG: %d pass, %d fail' % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ('__main__', 'w4_n924_export_diag_gui_check'):
    sys.exit(main())
