# Lifecycle recovery guide

This guide describes diagnosis of the transactional Windows lifecycle engine.
It is for release engineering and support; ordinary users should use the signed
installer's repair or rollback action.

## Safety rules

Do not delete `.transactions`, `install-state.json`, or a version slot before
capturing them. Do not edit the state file by hand. Do not remove a slot named by
`active_slot` or `previous_slots`. Keep the application root and user-data root
separate. User data is preserved unless the exact purge confirmation is supplied.

Before recovery, record the application root, user-data root, installer or bundle
digest, current process list, filesystem timestamps, state file, journals, and
`lifecycle-evidence.jsonl`. Hash copied diagnostic material.

## State interpretation

`install-state.json` names the active immutable slot, its product version and
content digest, up to ten rollback slots, install/update timestamps, and a
monotonic generation. A missing active slot, an active digest mismatch, duplicate
rollback entries, or a rollback entry without a slot is inconsistent and should
be preserved for investigation.

Each bundle slot is independently verifiable from `bundle-manifest.json`. The
manifest is authoritative for file paths, sizes, and SHA-256 digests. Extra files,
missing files, links, unsafe paths, and case collisions cause verification failure.

## Journal phases

`prepared` means the prior state is authoritative and destructive work has not
been committed. `copied` means candidate bytes may exist but are not active.
`verified` means staged candidate bytes passed manifest verification. `committed`
means the journal contains an after-state that recovery may reapply.

For install and upgrade, recovery restores the before-state for every phase before
`committed` and removes only a candidate slot created by that transaction. A slot
already named by the old active or rollback chain is protected. For `committed`,
recovery reapplies the recorded after-state.

For repair, the journal is written before the corrupt active slot is renamed. The
candidate is copied to a transaction-specific staging slot and verified. Recovery
before commit restores the diagnostic slot to the active name and removes staging.
Recovery after commit keeps the verified active slot and removes diagnostic and
staging directories. This ordering prevents state from pointing to a missing slot.

For uninstall, recovery restores the recorded before-state when possible. Because
application slots may already have been deleted, production installer testing must
exercise interruption and reboot behavior on supported Windows images. Local fault
injection is not a substitute for OS-level power-loss testing.

## Automated recovery

Invoke the lifecycle CLI with the exact application and user-data roots and the
`recover` action. It obtains the single-writer lock, processes journals in sorted
order, fsyncs atomic state replacements, and removes only successfully recovered
journals. Run verification immediately afterward.

If the writer lock exists, first determine whether its recorded process still owns
an operation. Do not remove an active lock. For a demonstrably stale lock, preserve
a copy and record the reason and operator before removal according to support
policy. The engine intentionally does not guess that a lock is stale.

## Repair media

Repair accepts only media whose verified content digest matches the digest recorded
for the active installation. A matching version string is insufficient. Media with
untracked files, modified bytes, missing provenance, or an invalid manifest is
rejected before mutation.

Repair of an intact installation is refused. This avoids unnecessary writes and
prevents repair from being used as an implicit downgrade or upgrade. Use the
explicit upgrade or rollback operation for version changes.

## Common outcomes

An empty transaction directory with a verified active slot is healthy. A journal
remaining after recovery indicates parsing, format, filesystem, or permission
failure; preserve it and the error. A verified active slot plus orphan unreferenced
slots is not immediately destructive, but promotion should stop until provenance
and ownership are established.

A corrupt active slot with no journal requires matching verified repair media. A
missing active slot with no journal is evidence of external deletion or an older
unsafe repair path and should be escalated. Do not select a rollback slot merely by
directory timestamp; use the recorded chain and verify the bundle first.

## Deterministic investigation

`lifecycle_matrix.py` covers the defined lifecycle cells. `lifecycle_fuzz.py`
executes deterministic state-machine campaigns and records the seed, operation,
argument, before/after state digests, outcome, and invariants for every step.
Replay a failure with the same seed, scenario count, and step count in a new root.
Never overwrite the original campaign directory.

The invariant set requires disjoint roots, an existing active slot, consistent
rollback references, successful active verification when an operation completes,
no remaining recoverable journal, and no leaked writer lock. A state-campaign
failure blocks the local qualification even when the fixed seed later passes;
retain both runs and link the corrective change.

## Escalation package

Provide support engineering with:

- exact FoamCAD and installer versions;
- source revision and bundle manifest digest;
- application and user-data root paths;
- install state and all journals;
- lifecycle evidence log;
- verified media or its digest and provenance;
- filesystem inventory and hashes;
- campaign seed and trace when applicable;
- OS version, architecture, privilege mode, and relevant security software;
- the attempted operation and observed checkpoint or failure;
- confirmation that user data was preserved.

Do not include customer geometry or credentials unless the customer explicitly
authorizes secure transfer under the applicable support process.

## Closing an incident

Close only after the active slot verifies, rollback references resolve, journals
and locks are clean, user data is accounted for, and the corrective lifecycle
matrix and state campaign pass. For release artifacts, repeat clean-machine install,
upgrade, rollback, repair, and uninstall testing and create a new evidence chain.
The incident record should link the failing and corrected qualification roots.
