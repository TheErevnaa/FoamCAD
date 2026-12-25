# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-6-10, F-6-11: a saved part file dropped on an assembly goes into that assembly, and the question for its
configuration is asked only for a part that has some, by their names. Live window (Distribution/gui_evidence.py)."""
import os
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from p28_sr2_gui_common import Gui, check, finish, note, settle  # noqa: E402

import FoamApp  # noqa: E402
from PySide6 import QtCore, QtWidgets  # noqa: E402

seen = []


def answer():
    dialog = QtWidgets.QApplication.activeModalWidget()
    if dialog is not None:
        seen.append([box.itemText(i) for box in dialog.findChildren(QtWidgets.QComboBox) for i in range(box.count())])
        dialog.accept()


def main():
    from Gui import assembly_drop
    from Gui.commands import invoke
    from foamcad.facade.envelope import Quantity

    timer = QtCore.QTimer()
    timer.timeout.connect(answer)
    timer.start(300)
    folder = tempfile.mkdtemp()
    paths = []
    for name in ("Plain", "Sizes"):
        part = FoamApp.newDocument(name)
        part.addObject("Part::Cylinder", name + "Pin")
        part.recompute()
        settle(300)
        if name == "Sizes":
            invoke("PARAM.REGISTER", name="Tall", value=Quantity(10.0, "mm"), minimum=Quantity(1.0, "mm"))
            invoke("PARAM.BIND.PROPERTY", parameter="tall", object="SizesPin", property="Height")
            for config, height in (("low", 10.0), ("high", 40.0)):
                invoke("PARAM.CONFIG.ADD", name=config, values={"tall": Quantity(height, "mm")})
            settle(500)
        paths.append(os.path.join(folder, name.lower() + ".foamcad"))
        part.saveAs(paths[-1])
        FoamApp.closeDocument(part.Name)
    top = FoamApp.newDocument("Top")
    settle(500)
    invoke("CAD.ASSEMBLY.CREATE", name="Asm")
    settle(800)
    top.saveAs(os.path.join(folder, "top.foamcad"))
    name = top.Name
    settle(500)
    for path, part, asked in ((paths[0], "PlainPin", []), (paths[1], "SizesPin", ["(as modelled)", "high", "low"])):
        del seen[:]
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(top.Asm)
        assembly_drop.drop_into_assembly([path], None)
        settle(4000)
        parts = [o.LinkedObject.Name for o in top.Asm.Group if getattr(o, "LinkedObject", None) is not None]
        check(part in parts, "%s is in the assembly: %s" % (part, parts))
        check(FoamApp.ActiveDocument.Name == name, "the assembly stays the active document: %s" % FoamApp.ActiveDocument.Name)
        check(seen == ([asked] if asked else []), "the configurations offered for %s: %s" % (part, seen))
    timer.stop()


settle(1500)
try:
    main()
except Exception as exc:  # noqa: BLE001 - the session is closed and the reason is in the record
    note(traceback.format_exc())
    check(False, "script: %s" % exc)
finish("P38 DROP PART FILE")
