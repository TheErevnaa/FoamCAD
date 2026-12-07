# Clean-Windows qualification

Windows qualification executes outside the repository on disposable clean
images. The repository produces the exact matrix and validates returned results.
It cannot substitute local synthetic lifecycle tests for real installer, trust,
privilege, reboot, and OS behavior.

## Policy axes

The checked-in policy covers supported Windows client and Worker server builds,
x86-64 architecture, Pro/Enterprise or Server editions, standard-user and
administrator privilege, interactive and silent installer modes, clean and
supported predecessor states.

Every axis is expanded into explicit cells. A result references the matrix
SHA-256 and installer SHA-256. Changing either requires a new matrix.

## Required scenarios

Each cell runs clean install, first launch, existing-profile launch, upgrade,
rollback, corruption repair, uninstall with user-data preservation, explicit
purge, locked-file/reboot handling, moved-path launch, signature trust, and
offline install.

Scenarios contain named assertions and observed values. Every assertion must
pass for a passing scenario. Blocked and failed scenarios fail the cell.

## Machine identity

Results record machine and snapshot identifiers, clean-image and real-Windows
attestations, OS build, architecture, edition, hypervisor, operator, and
timestamps. OS build and edition must fall inside the requested target.

Each cell uses a unique clean snapshot. Reusing one snapshot between cells risks
state leakage and fails the matrix assessment. The operator identity must be
named; `unknown` is not acceptable.

## Attachments

At minimum retain system inventory, installer log, launch log, uninstall log,
and signature verification. Paths are rooted under the matrix workspace and
each attachment has size and SHA-256. Missing, linked, duplicated, or modified
attachments fail the cell.

Screenshots may supplement but cannot replace machine-readable assertions and
logs. Do not attach credentials or customer data.

## Trust verification

The clean image must not contain developer test roots. Verify native binaries
and installer through the Windows trust provider, expected certificate identity,
SHA-256 digest, and RFC 3161 timestamp. Offline installation must perform no
network retrieval.

## Result ownership

The VM operator returns evidence without local editing. If validation fails,
rerun the exact cell or generate a new matrix for changed bytes. Preserve failed
results as part of the release audit trail.
