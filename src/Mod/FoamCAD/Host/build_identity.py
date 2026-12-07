# SPDX-License-Identifier: LGPL-2.1-or-later
"""Identity of the build an offloaded result must come from (BUG-411/562).

Both sides of an offload (the GUI host `FoamCAD.exe` and the worker `FoamCADCmd.exe`) run the same
module tree but are separate binaries linked at different moments, so `FoamApp.Version()` carries a
different git short hash on each whenever the tree is dirty. Comparing it refused every offloaded
result. The identity is therefore the FoamCAD version numbers plus the `tree_digest` that
`Distribution/locked_build.py` writes to `<module>/.build_manifest.json`: it changes when any
FoamCAD file a build copied changes, and is equal for the two binaries of one build. Without a
manifest (an installed tree) only the version numbers count.

Loaded by path from `offload_entry.py` (no `Host` package import in the worker), so keep it
standalone: standard library only.
"""
import json
from pathlib import Path

MANIFEST_NAME = ".build_manifest.json"


def tree_digest(module_dir):
    try:
        manifest = json.loads((Path(module_dir) / MANIFEST_NAME).read_text(encoding="utf-8"))
        return str(manifest.get("tree_digest", ""))
    except (OSError, ValueError, AttributeError):
        return ""


def build_identity(module_dir=None, version=None):
    """`<major.minor.patch>|<tree digest>`; ``version`` is FoamApp.Version() (None: read it)."""
    if module_dir is None:
        module_dir = Path(__file__).resolve().parents[1]
    if version is None:
        try:
            import FoamApp  # noqa: PLC0415
            version = FoamApp.Version()
        except Exception:  # noqa: BLE001 - outside FoamCAD there is no identity
            return ""
    return "%s|%s" % (".".join(str(part) for part in tuple(version)[:3]), tree_digest(module_dir))
