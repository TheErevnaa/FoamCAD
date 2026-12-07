# SPDX-License-Identifier: LGPL-2.1-or-later
"""Runtime capability registry and operating-mode governance (15.6, 15.8, 21.4)."""

from .modes import (
    DEFAULT_WORKSPACES,
    HIDDEN_WORKBENCHES,
    RETAINED_WORKBENCHES,
    BuildProfile,
    Extension,
    ExtensionTrust,
    ModePolicy,
    MutationClass,
    OperatingMode,
    default_policy,
    resolve,
)
from .registry import (
    AutomationSafety,
    Availability,
    Capability,
    CapabilityRegistry,
    RegistryError,
    ReleaseClass,
    default_matrix_path,
    registry,
)

__all__ = [
    "DEFAULT_WORKSPACES",
    "HIDDEN_WORKBENCHES",
    "RETAINED_WORKBENCHES",
    "AutomationSafety",
    "Availability",
    "BuildProfile",
    "Capability",
    "CapabilityRegistry",
    "Extension",
    "ExtensionTrust",
    "ModePolicy",
    "MutationClass",
    "OperatingMode",
    "RegistryError",
    "ReleaseClass",
    "default_matrix_path",
    "default_policy",
    "registry",
    "resolve",
]
