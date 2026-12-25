# SPDX-License-Identifier: LGPL-2.1-or-later
"""Part 3 of 7 of the grid replay (see w6_grid_replay_gui_check.py).

Run: python Distribution/gui_evidence.py --timeout 900 --script Test/w6_grid_replay_3_gui_check.py
"""
import runpy
from pathlib import Path

if __name__ in ("__main__", "w6_grid_replay_3_gui_check"):
    runpy.run_path(str(Path(__file__).with_name("w6_grid_replay_gui_check.py")), {"SHARD": 3}, "__main__")
