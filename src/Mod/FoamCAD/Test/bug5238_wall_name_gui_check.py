# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5238 in the window: each enclosure tool offers Obstacle wall name with the subtraction, and Done names the walls.
Run: Distribution/gui_evidence.py --script Test/bug5238_wall_name_gui_check.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p38_jobs as J  # noqa: E402


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    from Gui import commands

    run = J.Run("BUG-5238 WALL NAME GUI", limit=170)

    def tool(command):
        doc = run.document(command.split("_")[1])
        house = doc.addObject("Part::Box", "House")
        doc.recompute()
        FoamGui.Selection.addSelection(doc.Name, house.Name)
        run.pump(timeout=0.3)
        FoamGui.runCommand(command)
        run.pump(timeout=0.5)
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if not run.check("%s: the panel has the field" % command, "obstacle_surface" in dock._foamcad_fields):
            return
        subtract, walls = (dock._foamcad_fields[n][0] for n in ("subtract_obstacles", "obstacle_surface"))
        before = walls.isVisibleTo(dock)
        subtract.setChecked(True)
        run.pump(timeout=0.3)
        run.check("%s: it shows with the subtraction only" % command, not before and walls.isVisibleTo(dock))
        walls.setText("house_walls")
        dock._foamcad_apply_button.click()
        run.check("%s: the domain is cut" % command,
                  run.pump(lambda: any(o.TypeId == "Part::Cut" for o in doc.Objects), 40))
        run.pump(timeout=1.0)
        names = [r.display_name for r in commands.session(doc)._regions.regions.values()]
        run.check("%s: the walls are named: %s" % (command, names), "house_walls" in names)

    for command in ("FoamCAD_EnclosureBox", "FoamCAD_EnclosureCylinder", "FoamCAD_EnclosureSphere",
                    "FoamCAD_EnclosureCustom"):
        run.case(tool, command)
    return run.end()


if __name__ in ("__main__", "bug5238_wall_name_gui_check"):
    sys.exit(main())
