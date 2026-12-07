# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCAD publication layer (Architecture Contract E).

The Publication Service is the only authority permitted to create an immutable
downstream package (Master Plan 15.1).
"""

from .manifest import (
    PACKAGE_VERSION,
    SCHEMA_VERSION,
    ManifestViolation,
    RuntimeManifest,
    SoftwareVersions,
    SurfaceEntry,
    UnitsAndFrame,
    VolumeEntry,
    assert_no_topological_tokens,
    build_manifest,
)

__all__ = [
    "PACKAGE_VERSION",
    "SCHEMA_VERSION",
    "ManifestViolation",
    "RuntimeManifest",
    "SoftwareVersions",
    "SurfaceEntry",
    "UnitsAndFrame",
    "VolumeEntry",
    "assert_no_topological_tokens",
    "build_manifest",
]
