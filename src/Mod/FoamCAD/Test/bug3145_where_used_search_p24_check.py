# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-J, BUG-3145: CAD.LAYOUT.WHERE_USED refuses a search folder that does not exist.

The Master Layout panel refuses it beside the field ("no such folder"); over MCP the operation scanned it as
nothing and answered with an empty report, so a typo looked like "nobody uses this interface".
Pass: a missing search folder is refused and named; an existing folder (and no search) still answers.
Run: python Distribution/run_checks.py --filter bug3145_where_used_search_p24_check --no-units --no-native
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("bug3145_where_used_search_p24_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-3145-")) / "bug3145"
S = J.step
MISSING = str(Path(tempfile.gettempdir()) / "foamcad-no-such-folder-3145")
EXISTING = tempfile.mkdtemp(prefix="p24-3145-search-")
results = {}


def one(c, label, *steps):
    result, error = J.run_recipe(c, label, list(steps))
    ok = bool(isinstance(result, dict) and result.get("ok") and not error)
    err = (result or {}).get("error") or {}
    results[label] = {"ok": ok, "error": err}
    return ok, str(err.get("message") or error or "")


c = J.Client(OUT / "session", checkpoints=False, reply_timeout=180)
try:
    ok, message = one(c, "missing", S("CAD.LAYOUT.WHERE_USED", "W", search=[MISSING]))
    lane.check(not ok and "no such folder" in message and MISSING in message,
               "a search folder that does not exist is refused and named", message)
    ok, message = one(c, "existing", S("CAD.LAYOUT.WHERE_USED", "W", search=[EXISTING]))
    lane.check(ok, "an existing search folder still answers", message)
    ok, message = one(c, "none", S("CAD.LAYOUT.WHERE_USED", "W"))
    lane.check(ok, "no search still answers", message)
finally:
    c.close()
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "result.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
