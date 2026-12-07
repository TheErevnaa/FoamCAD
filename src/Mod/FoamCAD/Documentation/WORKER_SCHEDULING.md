# Worker Scheduling and Crash Containment

## Scheduled job

A study driver schedules a versioned job rather than an arbitrary command. The job
binds candidate, study contract, document, parameter set, impact contract,
approved operation, priority, attempt limit, wall time, memory, output size, and
creation time. Its canonical digest is the execution identity.

## Lease

The scheduler leases one attempt to one pinned Worker environment. The lease
binds job digest, worker identity, environment digest, attempt number,
issue/expiry times, and nonce. Attempts beyond the configured maximum are
rejected before execution.

## Attempt lifecycle

Valid states are leased, running, succeeded, failed, cancelled, and expired.
Qualification evidence records a terminal state. Leased or running records are
incomplete, not successful.

A successful attempt requires:

1. exact job and lease binding;
2. start and finish inside lease validity;
3. zero exit code;
4. peak memory within limit;
5. output bytes within limit;
6. content-addressed output digest; and
7. immutable publication receipt.

A cancelled attempt requires cancellation evidence. Cancellation terminates the
process tree, closes streams, rejects late outputs, and cleans the controlled
working root. It never deletes input or publication roots.

## Retry

Each retry gets a new lease and attempt ID. Preserve failures. Only one terminal
attempt may successfully publish a job; multiple successful attempts are a
split-brain finding. The publication layer prevents mutable overwrite.

## Crash evidence

Crashes and forced terminations record candidate, process role, executable and
environment digests, exit and exception codes, dump digest and size, privacy
flags, and occurrence time. Dumps containing secrets always fail handling.
User-geometry dumps require explicit approved handling.

## Recovery linkage

Forced-termination qualification links crash evidence to discovery, restored
document, backup, original preservation, structural validation, semantic loss,
and recovery time. Missing linkage is incomplete. Wrong crash identity,
recovery before crash, changed original, invalid structure, or semantic loss
fails the result.

## Controller survival

The controlling process remains outside the kernel Worker. It uses bounded
stdout/stderr capture and full-stream hashes, enforces timeout, and terminates
the child tree. Worker crash cannot mutate scheduler state into success.

## Publication

Worker output is copied into an immutable repository through a candidate-bound
publication request. The receipt binds object and version IDs, source and stored
digests, size, immutability, channel, repository, operator, and publication time.
Changed or mutable objects fail.

## Gate interpretation

Local scheduling, process-host, crash, recovery, and publication mechanisms
close implementation gaps in Phase 5. Gate H still requires the package-export journeys
through pinned production-like environments, and Gate I still requires
forced-termination observations from supported clean environments.
