# SPDX-License-Identifier: LGPL-2.1-or-later
"""Part 4 of 6 of the BUG-5054 check (see bug5054_round_keeps_edge_gui_check.py).

Run: python Distribution/gui_evidence.py --timeout 900 --script Test/bug5054_round_keeps_edge_4_gui_check.py
"""
import runpy
from pathlib import Path

if __name__ in ("__main__", "bug5054_round_keeps_edge_4_gui_check"):
    # not as "__main__": the program's own commands (an edit in Properties) run in that module and need its names
    runpy.run_path(str(Path(__file__).with_name("bug5054_round_keeps_edge_gui_check.py")), {"SHARD": 4},
                   "bug5054_round_keeps_edge_gui_check")
