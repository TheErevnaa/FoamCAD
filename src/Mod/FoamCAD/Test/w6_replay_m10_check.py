# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-026 wave 6.1 model replay: M10 imported part (Schenkel.stp).

Rebuilds the model from Documentation/tutorials/m10-imported-part/recipe.json through the facade and grades it against
spec.json there (the SPEC's numbers). A failure that is an open register row names it.

FoamCADCmd runs this file as a module named after it, so the check runs at import.
Run:  FoamCADCmd Test/w6_replay_m10_check.py      Judged by [PASS]/[FAIL] lines.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _model_replay  # noqa: E402

_model_replay.main("m10-imported-part")
