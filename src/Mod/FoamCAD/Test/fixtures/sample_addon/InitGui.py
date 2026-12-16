# SPDX-License-Identifier: LGPL-2.1-or-later
# Sample FoamCAD add-on (ADR-EXT-001, test fixture of the Add-on Manager). FoamCAD runs this file at GUI
# start for every folder of the user Mod folder, inside a function, so it is straight-line code.
import os
import sys

import FoamApp

_here = os.path.join(FoamApp.getUserAppDataDir(), "Mod", "sample.blocks")
if _here not in sys.path:
    sys.path.insert(0, _here)
try:
    import sample_blocks_addon
    sample_blocks_addon.install()
except Exception as _exc:  # never break FoamCAD start-up
    FoamApp.Console.PrintError("[SampleBlocks] add-on not loaded: %s\n" % (_exc,))
