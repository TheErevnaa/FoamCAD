# SPDX-License-Identifier: LGPL-2.1-or-later
"""Where the build tree and the Plan tree are, for tests that need them (BUG-239).

Defaults are the primary workspace layout: ``<repo>/build/release`` and a
``Plan/`` folder found by walking up from this module. A clone whose build or
Plan tree lives elsewhere names them instead of silently skipping:

    FOAMCAD_BUILD_DIR  the build tree root (holds bin/ and Mod/), e.g. D:/FoamCAD_clone/build
    FOAMCAD_PLAN_DIR   the Plan tree root (holds artifacts/ and tools/)
"""
import os
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]  # src/Mod/FoamCAD
REPOSITORY = MODULE.parents[2]  # foamcad-src


def build_dir() -> Path:
    override = os.environ.get("FOAMCAD_BUILD_DIR")
    return Path(override) if override else REPOSITORY / "build" / "release"


def build_bin() -> Path:
    return build_dir() / "bin"


def source_dir() -> Path:
    """The C++ source tree (``<repo>/src``), from the src copy of the tests or the build copy."""
    for folder in MODULE.parents:
        for candidate in (folder, folder / "src"):
            if (candidate / "Main" / "MainGui.cpp").is_file():
                return candidate
    return MODULE.parents[1]


def plan_dir() -> "Path | None":
    override = os.environ.get("FOAMCAD_PLAN_DIR")
    if override:
        return Path(override) if Path(override).is_dir() else None
    return next((folder / "Plan" for folder in MODULE.parents if (folder / "Plan").is_dir()), None)


def plan_path(relative) -> "Path | None":
    """*relative* ("Plan/artifacts/...") resolved in the Plan tree, or None when absent."""
    relative = Path(relative)
    if relative.parts and relative.parts[0] == "Plan":
        relative = Path(*relative.parts[1:])
    root = plan_dir()
    candidate = root / relative if root is not None else None
    return candidate if candidate is not None and candidate.exists() else None
