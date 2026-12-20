# SPDX-License-Identifier: LGPL-2.1-or-later
"""Operating modes, build profiles, and extension governance.

Master Plan 15.8 defines three user operating modes; 19.5 defines the build
profiles they run inside; 21.4 governs extensions.

The rule that gives this module teeth is 21.4:

    Unknown plugins shall mark the revision externally modified.

Combined with 3.5's third mutation class, an unknown extension means the
document may have changed in ways the Observer cannot classify, so publication
requires full certification. That is a deliberately conservative default: 27
lists "capability is visible but uncertified" and "native FoamCAD command
bypasses Facade" as distinct named risks, and an unaudited plugin is both at
once.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

#: One rule shared with the release registry audit (`release/extensions.py`):
#: a Worker build runs unattended, so no interactive (ribbon) extension loads.
WORKER_INTERACTIVE_REFUSAL = "Worker profile must not load interactive extensions"

#: `Extension.origin` values that contribute interactive UI.
INTERACTIVE_ORIGINS = frozenset({"ribbon"})


class BuildProfile(str, Enum):
    """Recommended build profiles (19.5)."""

    STANDARD = "standard"
    FULL = "full"
    WORKER = "worker"


class OperatingMode(str, Enum):
    """User operating modes (15.8)."""

    STANDARD = "standard"
    ADVANCED = "advanced"
    DEVELOPER = "developer"


class MutationClass(str, Enum):
    """The three mutation classes of 3.5."""

    GOVERNED = "governed"
    OBSERVED_NATIVE = "observed_native"
    EXTERNAL = "external"


class ExtensionTrust(str, Enum):
    """How much a loaded extension is trusted (21.4)."""

    CORE = "core"  # FoamCAD-owned
    APPROVED = "approved"  # audited, on the allowlist
    DECLARED = "declared"  # known and recorded, not audited
    UNKNOWN = "unknown"  # marks the revision externally modified


@dataclass(frozen=True)
class Extension:
    """A loaded module recorded in revision provenance (21.4)."""

    name: str
    version: str
    trust: ExtensionTrust
    origin: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "version": self.version,
            "trust": self.trust.value,
            "origin": self.origin,
        }


#: Workbenches visible by default in the curated FoamCAD workspace (19.1).
DEFAULT_WORKSPACES: tuple[str, ...] = (
    "FoamCADModel",
    "FoamCADDirectEdit",
    "FoamCADPrepare",
    "FoamCADNamedRegions",
    "FoamCADParameters",
    "FoamCADValidatePublish",
)

#: Retained and accessible in Advanced mode (19.2).
#: 3.3 is emphatic that these are not deleted: "Irrelevant workbenches may be
#: hidden from the default FoamCAD workspace, but they should not be physically
#: removed until there is strong dependency, testing, licensing, maintenance,
#: and product evidence."
RETAINED_WORKBENCHES: tuple[str, ...] = (
    "PartWorkbench",
    "PartDesignWorkbench",
    "SketcherWorkbench",
    "SurfaceWorkbench",
    "DraftWorkbench",
    "SpreadsheetWorkbench",
    "AssemblyWorkbench",
    "MeshWorkbench",
    "MeasureWorkbench",
    "ImportWorkbench",
)

#: Retained but normally hidden (19.3). Present in Full builds.
HIDDEN_WORKBENCHES: tuple[str, ...] = (
    "TechDrawWorkbench",
    "BIMWorkbench",
)


@dataclass
class ModePolicy:
    """What a given build profile + operating mode permits.

    Constructed via `resolve`, which encodes 15.8 and 19.5 rather than leaving
    the combinations to each caller's memory.
    """

    profile: BuildProfile
    mode: OperatingMode
    python_console: bool
    native_workbenches: bool
    hidden_workbenches: bool
    unrestricted_python: bool
    requires_locked_manifest: bool
    marks_revision_developer_modified: bool
    visible_workbenches: tuple[str, ...] = ()
    extensions: list[Extension] = field(default_factory=list)

    # -- governance decisions -------------------------------------------

    def may_load(self, extension: Extension) -> tuple[bool, str]:
        """21.4: Standard and Worker builds load only approved modules."""
        if self.profile == BuildProfile.WORKER and extension.origin in INTERACTIVE_ORIGINS:
            return False, f"{extension.name}: {WORKER_INTERACTIVE_REFUSAL}"
        if extension.trust in (ExtensionTrust.CORE, ExtensionTrust.APPROVED):
            return True, "approved module"

        if self.requires_locked_manifest:
            return (
                False,
                f"{extension.name} is {extension.trust.value}; the "
                f"{self.profile.value} profile loads only approved modules "
                f"under a locked extension manifest (21.4)",
            )

        # `==`, not `is`. ExtensionTrust is a str-Enum, so value comparison is
        # exact. Identity is not stable here: FoamCAD purges and re-imports
        # `foamcad.*` at runtime, which rebuilds this enum as a new class, and
        # an `is` test against a member held by an earlier import then returns
        # False -- letting an unknown extension through this gate with no
        # finding recorded at all. A containment gate must never fail open.
        if extension.trust == ExtensionTrust.UNKNOWN and not self.native_workbenches:
            return (
                False,
                f"{extension.name} is unknown and {self.mode.value} mode does not "
                f"permit unaudited extensions",
            )

        return (
            True,
            f"{extension.name} is {extension.trust.value}; it will be recorded in "
            f"revision provenance and may mark the revision externally modified",
        )

    def register(self, extension: Extension) -> None:
        permitted, reason = self.may_load(extension)
        if not permitted:
            raise PermissionError(reason)
        self.extensions.append(extension)

    @property
    def has_unknown_extensions(self) -> bool:
        return any(e.trust == ExtensionTrust.UNKNOWN for e in self.extensions)

    @property
    def marks_externally_modified(self) -> bool:
        """3.5 class 3 / 21.4: an unknown plugin means the document may have
        changed in ways the Observer cannot classify."""
        return self.has_unknown_extensions

    def mutation_class(self, *, via_facade: bool) -> MutationClass:
        """Classify a mutation under this policy (3.5)."""
        if self.marks_externally_modified:
            return MutationClass.EXTERNAL
        if via_facade:
            return MutationClass.GOVERNED
        return MutationClass.OBSERVED_NATIVE

    def requires_full_certification(self) -> tuple[bool, str]:
        """Whether a revision produced under this policy may publish without
        full recertification (15.8, 21.4)."""
        if self.marks_externally_modified:
            unknown = [e.name for e in self.extensions if e.trust == ExtensionTrust.UNKNOWN]
            return True, f"unknown extensions loaded: {sorted(unknown)} (21.4)"
        if self.marks_revision_developer_modified:
            return (
                True,
                "developer mode: revisions are developer-modified and require full "
                "certification before unattended publication (15.8)",
            )
        return False, ""

    def provenance(self) -> dict:
        """Extension record for the revision (21.4, 16.2)."""
        return {
            "build_profile": self.profile.value,
            "operating_mode": self.mode.value,
            "extensions": [e.to_dict() for e in self.extensions],
            "externally_modified": self.marks_externally_modified,
            "developer_modified": self.marks_revision_developer_modified,
        }


def offered_modes(profile) -> tuple:
    """D-B093-3: the operating modes *profile* can run, in menu order (the UI Mode window lists only these)."""
    offered = []
    for mode in OperatingMode:
        try:
            resolve(profile, mode)
        except ValueError:
            continue
        offered.append(mode)
    return tuple(offered)


def resolve(profile: BuildProfile, mode: OperatingMode) -> ModePolicy:
    """Build the policy for a profile + mode pair (15.8, 19.5).

    Raises on incoherent combinations rather than silently degrading. A Worker
    build in Developer mode is the combination that matters: 19.5 requires the
    Worker profile to have "no unrestricted Python console", and 15.8 requires
    Developer mode to provide one. Those cannot both hold, and quietly picking a
    winner would mean an unattended job running under a policy nobody chose.
    """
    # `==`/`!=` throughout this function, never `is`. BuildProfile and
    # OperatingMode are str-Enums, so value comparison is exact; identity is not
    # stable, because FoamCAD purges and re-imports `foamcad.*` at runtime and
    # that rebuilds both enums as new classes. Every gate below then reads False
    # against a member held by an earlier import: the two incoherent cells stop
    # raising, and `requires_locked_manifest` silently goes False for a Worker
    # build -- the profile that runs with nobody watching loses the very check
    # 19.5 exists to impose. A containment gate must never fail open.
    if profile == BuildProfile.WORKER and mode != OperatingMode.STANDARD:
        raise ValueError(
            f"the Worker profile cannot run in {mode.value} mode: 19.5 requires a "
            f"locked extension manifest and no unrestricted Python console, which "
            f"{mode.value} mode contradicts. Use the Standard or Full profile for "
            f"interactive {mode.value} work."
        )

    if profile == BuildProfile.STANDARD and mode == OperatingMode.DEVELOPER:
        raise ValueError(
            "the Standard profile cannot run in Developer mode: 15.8 restricts "
            "Standard mode to audited modules with no unrestricted Python. Use the "
            "Full profile for development."
        )

    visible: tuple[str, ...] = DEFAULT_WORKSPACES
    if mode in (OperatingMode.ADVANCED, OperatingMode.DEVELOPER):
        visible = visible + RETAINED_WORKBENCHES
    if profile == BuildProfile.FULL and mode != OperatingMode.STANDARD:
        visible = visible + HIDDEN_WORKBENCHES

    return ModePolicy(
        profile=profile,
        mode=mode,
        python_console=mode == OperatingMode.DEVELOPER,
        native_workbenches=mode in (OperatingMode.ADVANCED, OperatingMode.DEVELOPER),
        hidden_workbenches=profile == BuildProfile.FULL
        and mode != OperatingMode.STANDARD,
        unrestricted_python=mode == OperatingMode.DEVELOPER,
        requires_locked_manifest=profile == BuildProfile.WORKER,
        marks_revision_developer_modified=mode == OperatingMode.DEVELOPER,
        visible_workbenches=visible if profile != BuildProfile.WORKER else (),
    )


def default_policy(profile: BuildProfile = BuildProfile.STANDARD) -> ModePolicy:
    """The out-of-box policy: Standard mode, curated workspaces only (15.8)."""
    return resolve(profile, OperatingMode.STANDARD)
