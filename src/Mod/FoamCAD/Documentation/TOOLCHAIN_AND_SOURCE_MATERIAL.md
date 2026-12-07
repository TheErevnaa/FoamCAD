# Toolchain and Corresponding-Source Qualification

Production distribution requires more than a successful compiler exit. The
exact build tools and the corresponding-source package must be independently
auditable. FoamCAD supplies deterministic policy evaluation; clean build hosts
remain responsible for capturing real executable, signature, and archive
observations.

## Pinned toolchain

A tool requirement binds product, version, relative executable location,
executable SHA-256, architecture, purpose, and redistribution status. A clean
host observation additionally records the publisher, signature result, and a
digest of the captured version output.

Qualification fails when a required tool is missing, an unapproved tool is
included in the observed build environment, any pinned field differs, the
publisher is absent, or the executable signature is invalid. The campaign
requires at least two host identities and two image identities. Reusing one VM
snapshot under two host labels does not establish independence.

The requirement set should cover at least:

- CMake and the selected generator;
- the supported MSVC and Windows SDK components;
- Python and packaging dependencies;
- NSIS and all loaded NSIS plug-ins;
- native inspection and signing utilities; and
- archive, SBOM, and schema-validation utilities.

Tool observations are not permission to ship build tools. Redistribution is a
separate licensing disposition.

## Corresponding-source package

Each source component binds its identity, version, license expression, source
archive path and digest, build instructions, optional patch series, and
optional written offer. The audit checks existence, bytes, non-empty build
instructions, ZIP integrity, safe member names, case-folded uniqueness,
expanded-size limits, and extreme compression ratios.

The source inventory must be compared bidirectionally with the reviewed SBOM.
An SBOM component without a source disposition and a source component absent
from the SBOM are both findings. Whether a component legally requires source
is decided by the licensing review; the audit ensures that the reviewed
disposition is backed by concrete material.

Source archives must contain the preferred form for modification, applicable
patches, interface or generator inputs, and sufficient build instructions for
the pinned toolchain. A repository URL alone is not a sealed source archive.

## NSIS compilation

Generated NSIS source is bound to the runtime-manifest digest. Compilation is
executed outside the deterministic core using direct `makensis` arguments,
never a shell command. The observation records the compiler and plug-in
digests, arguments, captured output digests, exit code, output bytes, duration,
host, and timestamps.

The installer must be reproduced on two independent hosts. Candidate, NSIS
source, payload manifest, output digest, and output size must agree. Signing
happens only after reproducibility comparison because Authenticode necessarily
changes the installer bytes.

## Required hand-off artifacts

The release archive retains the pinned tool requirements, two host campaigns,
corresponding-source audit, rendered third-party notices, native SBOM,
license-review record, NSIS source attestation, compiler observations,
reproducibility evaluation, unsigned installer digest, and signed distribution
receipts. Stale or candidate-mismatched inputs remain promotion blockers.
