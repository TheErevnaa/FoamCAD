# Autosave and Forced-Termination Recovery

## Safety objective

Recovery must increase the number of good copies. It must never overwrite the
only known-good source before a restored copy is verified.

## Candidate creation

Autosave copies the document into a document-specific recovery directory,
fsyncs the temporary payload, atomically renames it, and writes digest-bound
metadata. Metadata contains:

- document ID;
- source path and source digest;
- autosave filename and digest;
- creation time;
- source revision;
- monotonic sequence;
- metadata-body digest.

An incomplete temporary file has no metadata and is not presented as a
recoverable candidate.

## Discovery states

| State | Meaning | Default action |
|---|---|---|
| recoverable | payload and metadata match; source differs or is absent | offer restore |
| stale | source already has identical bytes | retain briefly, then expire |
| corrupt | metadata/payload missing or digest mismatch | quarantine |
| superseded | newer recoverable candidate exists for the document | retain by policy |
| restored | verified restored copy created | retain receipt |
| quarantined | unsafe candidate moved out of active discovery | inspect/escalate |

Discovery never repairs corrupt metadata by guessing. It records a corrupt
candidate without echoing arbitrary file content.

## Startup workflow

1. Scan recovery roots before opening the normal recent-file list.
2. Validate metadata-body digest.
3. Validate payload digest.
4. Compare payload with current source when available.
5. Group candidates by document ID.
6. Mark older recoverable candidates superseded.
7. Present the newest recoverable candidate and source status.
8. Allow preview metadata without mutating files.
9. Restore only after explicit user choice in GUI mode.
10. In Worker mode, follow the job’s predeclared recovery policy.

## Restore

Restore rechecks candidate bytes after selection. If destination exists, it is
copied to a timestamped pre-recovery backup. Candidate bytes are copied to a
temporary destination, hashed, then atomically renamed. The receipt records
candidate ID, restored path, restored digest, backup path, time, and verified
status.

Open and validate the restored copy before deleting anything.

## Quarantine

Quarantine moves payload and metadata to a new candidate-specific directory
and adds a quarantine record. It refuses an existing destination. The operation
does not delete evidence and is reversible by an operator.

## Retention

Retention applies only to stale or superseded candidates. It never selects the
newest recoverable or corrupt candidate for automatic deletion. Keep count,
age, and storage ceilings are policy inputs and must be disclosed.

## Recovery campaign

The required campaign contains 27 cells: Standard, Full, and Worker modes
across nine fault points:

1. after journal write;
2. during copy;
3. before activation;
4. after activation;
5. during document save;
6. during publication;
7. worker timeout;
8. worker crash;
9. disk full.

Every cell checks:

- recovery discovered;
- last good copy opens;
- partial files quarantined;
- semantic state valid;
- user data preserved.

## Forced-termination execution

Use a clean disposable environment. Inject only the declared fault point. Kill
the target process without graceful application shutdown. Restart using the
normal product launcher, not a test-only recovery function. Record process,
filesystem, event-log, and product evidence.

## Stop conditions

Stop and preserve the environment when:

- neither original nor candidate validates;
- source was overwritten before restored copy verification;
- semantic IDs disappear;
- publication contains partial output;
- active installer pointer names an incomplete slot;
- worker failure terminates the controller;
- cleanup deletes diagnostics needed for investigation;
- disk-full handling writes a valid-looking truncated file.

## User communication

Recovery UI must distinguish autosave from the source file, show timestamps and
paths, explain whether the source differs, and state that restore creates a new
copy. It must not call a corrupt or superseded candidate “recovered.”
