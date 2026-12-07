# Migration qualification

Migration is a release gate, not an import convenience. A current build may be
declared compatible with a predecessor only after the exact predecessor and
target artifacts complete the generated migration matrix.

## Matrix scope

`Distribution/migration_qualification.py plan` creates the cross-product of:

- every supported predecessor;
- the target release;
- application, document, preference, metadata, and recovery migration;
- every representative fixture class; and
- GUI and headless execution contexts.

The matrix digest is the immutable scope identifier. Results produced for a
different matrix are rejected, even if the human-readable cell names happen to
match. Adding a predecessor or fixture therefore creates a new qualification
scope and requires all cells to run again.

## Cell contract

Each external runner returns a `foamcad.migration-cell-result` document. It
must identify its matrix and cell, digest the source, migrated, and reopened
artifacts, and attach at least two immutable diagnostic artifacts. Paths are
relative to the result directory; absolute paths, parent traversal, symlinks,
missing files, and digest mismatches fail validation.

Every cell reports all of these assertions:

- the source opens under the supported predecessor;
- migration is idempotent;
- semantic identifiers and export names are preserved;
- parameters and geometry remain valid;
- the migrated artifact saves and reopens under the target;
- the original remains openable for rollback;
- user data is preserved; and
- no critical reference is silently remapped.

An assertion is evidence only when it includes both a Boolean outcome and an
observed-result description. A list of assertion names without observations is
not acceptable.

## Safety rules

Migration must be copy-on-write. The source artifact is preserved and the
result attests `source_preserved=true` and `user_data_preserved=true`.
Automatic critical remaps are forbidden. A migration can propose a critical
mapping for explicit user review, but it cannot count that proposal as success
or silently apply it.

Test doubles cannot close this gate. The external result explicitly attests
`test_double=false`, and the attachments allow QA to inspect the real source
and migrated state. Synthetic fixtures are useful in unit tests but do not
replace representative documents from each supported product era.

## Execution

Generate a matrix:

```powershell
python Distribution/migration_qualification.py plan `
  --predecessor 0.10.0 --predecessor 0.11.0 `
  --target 1.0.0 `
  --fixture-class simple --fixture-class complex --fixture-class damaged `
  --output migration-matrix.json
```

Run every cell on a clean machine with the named binaries, then assess the
returned result files:

```powershell
python Distribution/migration_qualification.py assess `
  --matrix migration-matrix.json `
  --result results\cell-001.json `
  --result results\cell-002.json `
  --output migration-qualification.json
```

The assessor is intentionally exhaustive: a missing cell fails the entire
qualification. Partial results remain useful diagnostics but are not a waiver.

## Release evidence

Archive the matrix, all cell results, every attachment, and the final
qualification together. Record their SHA-256 digests in the release evidence
chain. The release candidate must point to the assessment digest, not merely
to a directory or CI job URL.

Migration qualification is invalidated by a change to the target binary,
installer, migration code, fixture set, supported-predecessor policy, or
matrix. Documentation-only changes may be reviewed for non-impact, but that
review itself belongs in the approval record.
