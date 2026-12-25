# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-038 F-17-5, the last document is closed right after the section opened.

The cap waits 0.4 s for the plane to rest. With no document left by then its timer raised an exception, and the
exception hook wrote a crash report. Control: with time to cap, the cut faces are filled.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p38_jobs as J  # noqa: E402


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets
    run = J.Run("P38 SECTION CLOSE GUI", 300)
    raised, hook = [], sys.excepthook

    def note(kind, value, trace):
        raised.append("%s: %s" % (kind.__name__, value))
        hook(kind, value, trace)

    def dock():
        return next((d for d in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget)
                     if hasattr(d, "_foamcad_cap")), None)

    def section(wait):
        doc = run.document("Section")
        body = doc.addObject("Part::Box", "Body")
        body.Placement.Base = FoamApp.Vector(-5, -5, -5)   # across the plane through the origin
        doc.recompute()
        FoamGui.runCommand("FoamCAD_SectionPanel")
        run.pump(timeout=wait)
        return doc

    def capped():
        from Gui import job_host
        job_host.host().start_pool()   # `case` ended the workers, and a worker cuts the cap
        section(0.1)
        for on in (False, True):   # the panel is still open from the closed document: clip this view
            dock()._foamcad_enabled.setChecked(on)
        run.pump(lambda: dock() is not None and getattr(dock(), "_foamcad_cap_nodes", None), 20)
        run.check("control: the cut face is filled (%s)" % dock()._foamcad_status.text(), run.pump(lambda: dock() is not None and getattr(dock(), "_foamcad_cap_nodes", None), 1))

    def closed_early():
        doc = section(0.1)
        timer = getattr(dock(), "_foamcad_cap_timer", None)
        run.check("the cap still waits", timer is not None and timer.isActive())
        FoamApp.closeDocument(doc.Name)
        run.pump(timeout=2.0)
        run.check("no exception after the last document closed: %s" % raised, not raised)
        run.check("no document is left", not FoamApp.listDocuments())

    sys.excepthook = note
    try:
        run.case(closed_early)
        run.case(capped)
    finally:
        sys.excepthook = hook
    return run.end()


if __name__ in ("__main__", "p38_section_close_gui_check"):
    sys.exit(main())
