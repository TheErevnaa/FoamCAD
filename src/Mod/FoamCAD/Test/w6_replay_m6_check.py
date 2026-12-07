# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-026 wave 6.1 model replay: M6 bracket with ribs.

Rebuilds the model from Documentation/tutorials/m6-bracket/recipe.json through the facade and grades it against
spec.json there (the SPEC's numbers). A failure that is an open register row names it.

FoamCADCmd runs this file as a module named after it, so the check runs at import.
Run:  FoamCADCmd Test/w6_replay_m6_check.py      Judged by [PASS]/[FAIL] lines.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _model_replay  # noqa: E402

_model_replay.main("m6-bracket")
