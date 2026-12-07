# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1761 bisect: run a7_options_gui_check under the Qt image-factory mutex canary (H-8).

Writes the step-by-step tee and any LEAKED line to H-8/a7-canary.log (FOAMCAD_H8_LOG overrides). The
A7 script itself is exec'd unchanged in this namespace.
"""
import os
import tempfile
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import w4_h8_canary  # noqa: E402

LOG = os.environ.get("FOAMCAD_H8_LOG", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h8_a7_canary_gui_check-a7-canary.log"))
w4_h8_canary.install(LOG)
exec(compile((HERE / "a7_options_gui_check.py").read_text(encoding="utf-8"), str(HERE / "a7_options_gui_check.py"), "exec"),
     globals())
