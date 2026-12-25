# SPDX-License-Identifier: LGPL-2.1-or-later
"""The second set of panels of ``i18n_round_german_gui_check.py`` in a FoamCAD started in German: Pull (waiting for a
pick, on an edge with Action Surface, on a circle's rim, on a face), Import DXF, Offset Entities, Sketch Chamfer and
Fillet, the FoamMesh boxes, Save As onto a file open elsewhere and the status lines of linked files and saves.

    python Distribution/gui_evidence.py --script Test/i18n_round_german_tools_gui_check.py
"""
import os
import runpy
from pathlib import Path

os.environ["I18N_ROUND_PART"] = "tools"
runpy.run_path(str(Path(__file__).resolve().parent / "i18n_round_german_gui_check.py"))
