# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-25 helper: an independent OCCT reader for an exported STEP file.

Run in its OWN FoamCADCmd process by w4_n925_cfd_journey_check.py (so nothing is shared with the exporting run).
Imports nothing from foamcad.  Input path and output path come from the environment
(W4N925_STEP, W4N925_OUT); the result is a JSON file with solid/face counts and the volume.
"""
import json
import os

import Part

step = os.environ.get("W4N925_STEP", "")
out = os.environ.get("W4N925_OUT", "")
record = {"step": step, "ok": False}
try:
    shape = Part.read(step)
    record.update(ok=True, solids=len(shape.Solids), faces=len(shape.Faces),
                  volume=sum(s.Volume for s in shape.Solids), valid=bool(shape.isValid()),
                  closed=all(s.isClosed() if hasattr(s, "isClosed") else True for s in shape.Shells))
except Exception as exc:  # noqa: BLE001 - the record must say why
    record["error"] = "%s: %s" % (type(exc).__name__, exc)
if out:
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(record, handle)
