# Clean Build and Windows Qualification Lab

## Independence contract

Standard, Full, and Worker each require two passing observations from two hosts
and two clean roots. Reusing another directory on one contaminated workstation
does not establish independence. Host, image, snapshot, root, source, toolchain,
and environment identities are explicit evidence.

## Build request

A clean-build request binds candidate, source revision, source-archive digest,
profile, architecture, ordered commands, expected artifacts, environment
allowlist, and disabled-network mode. Commands invoke approved executables
directly and use relative working directories. Shell interpreters are rejected.

Environment allowlists cannot include Python, Qt, CMake, compiler, virtualenv,
or Conda override variables. The host begins from an empty environment and adds
only reviewed values. Tool locations are absolute and contained by approved
tool roots.

## Host preparation

1. Revert to the reviewed pristine image snapshot.
2. Verify image, snapshot, OS, account, integrity, and inventory digests.
3. Create a new root with a unique root identifier.
4. Copy the source archive and request through the controlled input channel.
5. Verify both digests independently.
6. Extract without links or path traversal.
7. Verify revision and clean source inventory.
8. Disable network access according to request policy.
9. Capture the effective environment without secrets.
10. Start the ordered command sequence.

## Command execution

The build host captures monotonic duration, exit code, timeout state, bounded
stdout/stderr, and hashes of complete streams. A failure or timeout stops the
sequence. Process creation never uses `shell=True`. Timeout termination escalates
from graceful termination to kill and waits for process exit.

After commands finish, the host inventories exactly the expected artifacts.
Missing and extra artifacts fail the observation. Each artifact records path,
size, SHA-256, and signature state.

## Campaign evaluation

Each observation must bind the exact request digest, clean source revision,
approved environment, command order, zero exit status, and expected artifacts.
For each profile, two valid observations must use different host and root IDs
and produce identical artifact paths, sizes, and SHA-256 values.

The campaign remains incomplete if any profile is absent, has fewer than two
valid observations, lacks independence, or differs byte-for-byte.

## Windows policy

Before a lifecycle or recovery cell, evaluate the environment against its
Windows policy: edition, release, minimum build, architecture, locale,
filesystem, long-path state, Secure Boot, free disk, integrity level, and
pending reboot. Remote sessions are recorded and invalidate GUI/performance
evidence even when they are acceptable for nonvisual installer cells.

## Cell leases

The coordinator issues one short-lived lease for a matrix cell and environment.
The lease binds campaign, matrix digest, cell ID, candidate digest, environment,
issue/expiry times, and unpredictable nonce. It cannot be reused for another
cell or environment.

The operator starts inside lease validity. An observation binds the full lease
digest, exact cell coordinates, pristine environment identity, operator, time
range, and the exact required assertion set. Missing or extra assertions fail.

Infrastructure loss is incomplete rather than passed. Product assertion
failure is fail. Both records remain append-only and retries receive new leases.

## Install inventory

Capture files, registry records, services, scheduled tasks, shortcuts,
associations, environment changes, and running processes before and after each
operation. Compare against the ownership manifest.

Install must create every owned item and no undeclared product-owned item.
Uninstall must remove every owned item, leave unowned items untouched, preserve
user-data roots, and leave no FoamCAD process running.

## Cleanliness

An environment is not pristine after an aborted cell until reverted to its
reviewed snapshot. Manual cleanup, uninstall, deletion of the install directory,
or a successful smoke test does not restore pristine status.

## Campaign closure

The lifecycle campaign passes only after all 30 specified cells pass. Recovery
passes only after all 27 cells pass. Exact Cartesian coverage is checked against
the frozen matrix digest. Unsupported or not-applicable decisions must be made
in the governed matrix before execution.

The local request, host runner, lease, platform, ownership, and aggregation code
does not count as a cell result. Only observations from the supported clean
Windows lab can close the matrices.
