# Production profile reproducibility

FoamCAD ships Standard, Full, and Worker profiles. Production qualification
requires two independent builds of all three from the same clean committed
revision. One matrix demonstrates build health; two matching matrices establish
the repository’s reproducibility criterion.

## Required profile behavior

Standard contains the curated FoamCAD GUI and the normal supported runtime.
Full contains the GUI plus the declared advanced/inherited closure. Worker is
headless: it must include FoamCADCmd and FoamCAD core modules but no FoamCAD GUI
executable, `InitGui.py`, or FoamCAD GUI package.

Profile names in CMake cache, build evidence, verification, and output path must
agree. Each matrix contains exactly one Standard, Full, and Worker profile.

## Clean-source rule

Production evidence must state `production: true` and `source_dirty: false`.
The same revision and branch must appear in every profile. Developer evidence
may be audited with the explicit diagnostic option, but cannot satisfy the
production profile requirement.

Generated and untracked source files count as dirtiness. Committing only a
subset of the tranche does not make the remaining build a clean production
artifact.

## Independent reproduction

Use separate build, install, and evidence roots. Prefer separate clean workers.
At minimum, roots must not overlap or reuse the same installed directory. Both
runs use the pinned toolchain and dependency lock.

The attestation inventories every installed regular file except explicitly
volatile debug/log material. It rejects symbolic links and case collisions.
Each inventory records relative path, size, SHA-256, executable flag, and native
flag. Standard, Full, and Worker are compared independently.

Reproduction requires matching inventory digests, artifact counts, byte counts,
and FoamCADCmd hashes for the same profile. A mismatch is investigated; it is
not waived merely because both binaries launch.

## Build commands

The build evidence must retain configure, build, and install commands and their
return codes. Tool paths and profile-specific arguments are normalized only for
identity comparison; the original command record remains available.

The production operator records compiler, linker, SDK, CMake, Ninja, Python,
Qt, OCCT, and dependency-lock identities. Native timestamps or debug databases
excluded from the portable inventory remain part of build diagnostics.

## Promotion

Do not sign or distribute a profile that fails attestation. If independent
outputs differ, preserve both matrices and locate the first differing path.
After correction, rebuild both roots from scratch and create a new attestation.

Reproducibility is necessary but not sufficient. The matching profile still
requires package, installer, Windows, migration, corpus, soak, integration, and
approval evidence.
