# Qualification Matrix Execution

## Purpose

The lifecycle and recovery matrices are executable release contracts. They are
not sampling suggestions and they are not spreadsheets in which an empty cell
can be interpreted as a pass. Every generated cell has a stable identifier,
explicit coordinates, a terminal decision, and content-addressed evidence.

The lifecycle contract expands to 30 cells. The recovery contract expands to
27 cells. A campaign is complete only when its result identifiers exactly equal
the specification identifiers. Extra, missing, duplicate, skipped, or renamed
cells make the campaign incomplete.

## Roles

The release operator provisions supported clean Windows environments and starts
each cell. The observer records environment identity, timestamps, commands, and
artifact digests. The QA authority reviews failures and completeness. The
release authority binds the accepted reports to the candidate digest. A person
who implemented a remediation may operate a rerun but cannot provide the only
independent approval for it.

## Environment identity

Record the following before product installation:

1. Windows edition, release, build, architecture, locale, and patch level.
2. Virtual-machine image identifier or physical-host inventory identifier.
3. Snapshot identifier and its creation time.
4. Account identifier, group memberships, integrity level, and elevation state.
5. Filesystem type, free space, long-path policy, and controlled-folder policy.
6. Installed prerequisite inventory and hashes of prerequisite installers.
7. Network policy, proxy configuration, and timestamp-service reachability.
8. Candidate identifier, revision, artifact hashes, and evidence policy hash.

Do not reuse a machine after a cell unless the specification explicitly makes
the prior state an input. Reverting to a reviewed pristine snapshot counts as a
new clean environment. Merely uninstalling the product does not.

## Lifecycle cell procedure

For each generated lifecycle cell:

1. Revert or provision the required clean environment.
2. Verify the snapshot identity and capture the pre-install inventory.
3. Copy the signed installer through the controlled artifact channel.
4. Verify its Authenticode signature, timestamp, digest, and candidate binding.
5. Execute the cell operation using the specified privilege configuration.
6. Capture installer exit status and bounded logs without exposing secrets.
7. Launch FoamCAD from the installed path, not from the build tree.
8. Execute the shipped smoke suite and record every assertion.
9. Verify the user-data root is disjoint from the program installation root.
10. Verify repair preserves documents and recreates only owned program files.
11. Verify rollback restores the prior immutable slot and schema compatibility.
12. Verify uninstall removes owned program files but preserves user documents.
13. Inventory residual services, processes, registry entries, scheduled tasks,
    shortcuts, caches, and program files.
14. Copy evidence to the append-only evidence store.
15. Emit a pass only when every mandatory assertion is observed.

Expected failure behavior is part of the cell. A standard-user cell may require
an elevation prompt or a controlled refusal. The expected refusal must be
specific and must leave no partial installation. An unexpected success under an
underprivileged token is a security finding, not a convenience.

## Upgrade and rollback

Upgrade cells begin with an independently verified supported predecessor. Save
the predecessor installer, installed-file manifest, settings schema, example
documents, and database state. Exercise documents from every supported schema.

The upgrade transaction creates a new immutable version slot. It never edits
the old slot in place. Activation occurs only after staged-file verification,
migration, post-install checks, and durable journal update. On failure, the
active pointer remains at or returns to the predecessor slot.

Rollback must be tested after successful launch of the candidate, after a
migration interruption, and after forced process termination where applicable.
User data created by a newer unsupported schema must be reported without silent
downgrade. Backups are immutable inputs and are never reused as working files.

## Recovery cell procedure

For each recovery cell:

1. Start from the specified document state and autosave generation.
2. Apply the specified interruption at the exact boundary.
3. Confirm the original document remains byte-for-byte unchanged until restore.
4. Restart through the supported launcher.
5. Confirm discovery classifies candidates as recoverable, stale, corrupt,
   quarantined, or unsupported as required.
6. Restore to a new path or create a verified backup before replacement.
7. Validate document structure, schema, referenced artifacts, and checksums.
8. Confirm corrupt candidates move to quarantine rather than disappearing.
9. Confirm retention removes only expired owned autosaves.
10. Record all UI choices and the equivalent headless result.

Recovery is not successful merely because a file opens. The restored document
must satisfy structural invariants and preserve the expected semantic objects.
Warnings and lost-object counts are evidence and must not be omitted.

## Evidence package

Each cell package contains:

- the matrix specification digest;
- cell identifier and exact coordinates;
- source and candidate provenance;
- environment identity and clean-snapshot assertion;
- command argument arrays with secrets redacted;
- start/end monotonic and wall timestamps;
- exit codes, bounded console captures, and full-stream hashes;
- screenshots only when they establish a visual assertion;
- before/after filesystem and registration inventories;
- result decision and findings;
- operator identity and evidence-record digest.

Screenshots are supporting observations, not substitutes for machine-readable
checks. Console truncation must be declared. The hash of the complete stream is
retained even when only a bounded prefix and suffix are stored.

## Retry policy

A retry does not overwrite the first result. Record a new attempt identifier
that references the same cell. Preserve failed attempts, diagnosis, remediation
revision, and invalidation chain. A pass on retry closes the cell only for the
new candidate and environment; it does not transform the prior failure.

Infrastructure failures are incomplete, not passed and not product failures.
Examples include a lost VM connection, exhausted evidence volume, unavailable
timestamp service, or corrupted snapshot. Repeated infrastructure instability
creates an operational finding that must be resolved before campaign approval.

## Campaign completion

The aggregator verifies exact cell coverage, unique coordinates, valid decision
values, evidence existence, digest integrity, provenance identity, and candidate
binding. A campaign passes only when all mandatory cells pass. Unsupported cells
require a scope decision made before execution; operators cannot declare a cell
not applicable after observing a failure.

Any change to installer contents, migration code, recovery code, supported
platforms, privileges, or matrix specification invalidates affected evidence.
The dependency graph computes transitive invalidation and the candidate remains
incomplete until every stale cell is rerun.
