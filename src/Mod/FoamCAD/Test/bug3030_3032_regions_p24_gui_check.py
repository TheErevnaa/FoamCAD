# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-D: BUG-3030, BUG-3032, ledger T350 / T360 and the D9 cells of the new fields (live).

Cases, fixtures and the steps that are test set-up are in w3d_live.py; this runs its behaviour half.
Run: python <gui_slot.py> <token> --runtime a --script Test/bug3030_3032_regions_p24_gui_check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
import w3d_live as W  # noqa: E402

L.run(W.behaviour, "bug3030_3032_regions_p24_gui_check")
