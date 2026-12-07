# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 H-11 (BUG-1880): a second, independent DXF consumer. Run as a separate process with an interpreter that has
ezdxf (never FoamCAD's own Python):

    python -I Test/w4_h11_ezdxf_audit.py <file.dxf> ...     -> JSON on the last stdout line

Strict means: `ezdxf.readfile` (not `recover`) parses the file, `Drawing.audit()` reports no error and **no fix**
(a fix is something the file got wrong that ezdxf repaired silently), and the modelspace entity census is returned
for comparison with what FoamCAD wrote. This is ezdxf's reading of the format, not AutoCAD's.
"""

from __future__ import annotations

import json
import sys


def audit(path):
    import ezdxf  # noqa: PLC0415

    out = {"file": path, "ezdxf": ezdxf.__version__}
    try:
        doc = ezdxf.readfile(path)
    except Exception as exc:  # noqa: BLE001 - the reason is the evidence
        out.update(read=False, error="%s: %s" % (type(exc).__name__, exc))
        return out
    report = doc.audit()
    census = {}
    for entity in doc.modelspace():
        census[entity.dxftype()] = census.get(entity.dxftype(), 0) + 1
    out.update(read=True, version=doc.dxfversion, census=census,
               errors=[str(e.message) for e in report.errors], fixes=[str(e.message) for e in report.fixes],
               strict_clean=not report.errors and not report.fixes)
    return out


if __name__ == "__main__":
    print(json.dumps([audit(p) for p in sys.argv[1:]], sort_keys=True))
