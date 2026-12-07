# Migration and Rollback

## Scope

Migration changes stored FoamCAD schemas. Upgrade changes application bytes.
They are related but not interchangeable. Every migration is versioned,
deterministic, backed up, validated, and recorded.

## Registry rules

- A migration step advances exactly one schema version.
- The registry contains at most one step for each schema/from-version pair.
- Skipped versions require explicit intermediate steps.
- Downgrade requires a separate reverse registry; it is never inferred.
- A missing path blocks opening in write mode.
- Unknown future versions are refused loudly.
- Migration functions receive a copy and return a new object.
- Running the same step twice from the same input must give the same digest.
- Every step sets the exact target schema and version.

## Protected invariants

Storage layout may change, but migration must preserve:

- document identity;
- source revision reference;
- semantic region IDs;
- published package identity/history;
- parameter identity and units;
- review state;
- revision ancestry;
- user-authored display names;
- export-name collision rules;
- unknown extension data unless policy explicitly rejects it.

## Procedure

1. Copy the original file and metadata to a backup path.
2. Hash the original bytes and decoded canonical representation.
3. Detect schema and version.
4. Resolve the complete registered path.
5. Run a dry migration in memory.
6. Validate schema, semantic invariants, names, units, and references.
7. Repeat from the original and compare digests.
8. Write a new file; never overwrite the only original.
9. Open the migrated copy in the target runtime.
10. Run validation and publication preflight.
11. Record each step’s before and after digest.
12. Retain the backup until acceptance and rollback window expire.

## Rollback after application upgrade

If the new application fails before data migration, switch the active runtime
slot back. If a project was migrated, reopen the preserved pre-migration backup
with the old runtime. Do not attempt an implicit schema downgrade.

If new work was saved only in the new schema, preserve both versions and
escalate. Never discard the newer project merely to make rollback appear
successful.

## Unsupported states

Stop and report when:

- schema is unknown;
- version is newer than supported;
- migration path is incomplete;
- step is nondeterministic;
- target version is not set;
- document or semantic identity changes;
- backup cannot be created or verified;
- target runtime cannot open the migrated copy;
- publication validation regresses;
- extension data cannot be preserved safely.

## Qualification matrix

For each supported source version, target version, Windows version, privilege
mode, and representative document class, record:

- backup created and verified;
- dry run passes;
- deterministic rerun digest;
- semantic invariants pass;
- target opens and saves copy;
- old runtime opens backup;
- user data preserved;
- unsupported future schema refused;
- forced interruption recovers to either original or complete migrated copy.

No single happy-path document qualifies migration.
