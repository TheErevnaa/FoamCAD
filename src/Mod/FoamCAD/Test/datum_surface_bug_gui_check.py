# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG: picking the XY plane and clicking Datum made a surface (datum-tool-20261015).

Run with ``Distribution/gui_evidence.py --script Test/datum_surface_bug_gui_check.py``.

The owner selected the XY plane, clicked Design > Datum and accepted; the
result was a Part surface, not a datum. Expected, from the GUI alone:

1. With an origin plane (whole object, no sub-element) selected, the Datum
   panel offers that plane in "Attach to" rather than falling back to World.
2. Done creates a datum plane (``Part::DatumPlane`` / ``PartDesign::Plane``):
   not a ``Part::Feature``, so no surface tool or export sees a face.
3. A World datum plane is a datum too, never a ``Part::Plane`` surface.
"""
from job_wait import wait_idle  # noqa: E402
import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle(ms=150):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


#: Datum features carry a display face in their Shape but are not surfaces.
DATUM_TYPES = ('Part::DatumPlane', 'PartDesign::Plane', 'App::Plane')


def is_surface(obj):
    return (obj.TypeId not in DATUM_TYPES and obj.isDerivedFrom('Part::Feature')
            and bool(getattr(obj.Shape, 'Faces', ())))


def datum_dock():
    window = Gui.getMainWindow()
    for dock in window.findChildren(QtWidgets.QDockWidget):
        if getattr(dock, '_foamcad_tool_id', '') == 'Datum' and dock.isVisible():
            return dock
    return None


def run_datum(doc, select):
    Gui.Selection.clearSelection()
    select()
    settle()
    before = {o.Name for o in doc.Objects}
    Gui.runCommand('FoamCAD_CreateDatum')
    settle(400)
    dock = datum_dock()
    check(dock is not None, 'Datum options panel opens')
    if dock is None:
        return None, None
    reference = dock._foamcad_fields['reference'][0].currentText()
    dock._foamcad_apply()
    wait_idle()
    settle(400)
    new = [doc.getObject(n) for n in {o.Name for o in doc.Objects} - before]
    if datum_dock() is not None:
        datum_dock()._foamcad_close()
        settle()
    return reference, new


def run():
    doc = App.newDocument('DatumSurfaceBug')
    body = doc.addObject('PartDesign::Body', 'Body')
    doc.recompute()
    settle()
    xy = next(o for o in body.Origin.OriginFeatures if o.Role == 'XY_Plane')

    reference, new = run_datum(doc, lambda: Gui.Selection.addSelection(doc.Name, xy.Name))
    print(f'picked {xy.Name} ({xy.TypeId}); Attach to = {reference!r}; created = '
          f'{[(o.Name, o.TypeId, o.isDerivedFrom("Part::Feature")) for o in new or ()]}', flush=True)
    check(reference not in (None, 'World'), 'a picked origin plane is offered as the Attach to reference')
    check(bool(new), 'Done creates an object')
    check(not any(is_surface(o) for o in new or ()), 'picking the XY plane creates no surface (Part::Feature face)')
    check(not any(o.TypeId == 'PartDesign::Body' for o in new or ()),
          'picking the Body\'s XY plane creates no second Body')
    planes = [o for o in new or () if o.TypeId in ('Part::DatumPlane', 'PartDesign::Plane')]
    check(len(planes) == 1, 'it creates exactly one datum plane')

    reference, new = run_datum(doc, lambda: None)
    print(f'nothing picked; Attach to = {reference!r}; created = '
          f'{[(o.Name, o.TypeId) for o in new or ()]}', flush=True)
    check(reference == 'World', 'with nothing picked the reference is World')
    check(not any(is_surface(o) for o in new or ()), 'a World datum plane is not a surface')

    App.closeDocument(doc.Name)
    print(f'datum_surface_bug_gui_check: {len(failed)} failed', flush=True)
    if failed:
        raise AssertionError('; '.join(failed))


run()
