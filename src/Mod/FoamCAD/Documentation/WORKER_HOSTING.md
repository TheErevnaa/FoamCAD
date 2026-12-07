# Out-of-Process Worker Hosting

## Boundary

The FoamCAD App layer does not spawn processes. `foamcad.agent.worker` provides
document-copy isolation inside a process; `Host.supervisor` provides crash and
resource containment outside the App security boundary. This separation keeps
arbitrary process execution unavailable to Facade commands and plugins.

## Admission contract

A worker request is accepted only when:

- protocol version is exactly supported;
- request and job identifiers use the restricted identifier grammar;
- command is an argv array, never shell text;
- executable resolves to an approved absolute path;
- workspace is a safe relative path below the approved workspace root;
- workspace is absent or empty;
- every input uses a safe relative path;
- every input exists below the approved source root;
- input size and SHA-256 match the request;
- expected output paths are unique after case folding;
- resource limits are inside policy bounds;
- environment keys use the restricted uppercase grammar;
- no argument or environment value contains NUL.

Rejected requests produce a terminal `protocol_error` result and a `rejected`
event. They do not start a child process.

## Workspace construction

Inputs are copied into a fresh workspace and re-hashed after copying. The child
receives only:

- an allowlisted base environment;
- request-declared environment variables;
- workspace-local `TEMP` and `TMP`;
- `FOAMCAD_WORKSPACE`.

The supervisor never passes the full interactive user environment by default.
It never sets `shell=True`.

## Resource controls

Every request declares:

| Limit | Meaning |
|---|---|
| `wall_seconds` | elapsed deadline enforced by the supervisor |
| `cpu_seconds` | total worker-family CPU allowance when process telemetry exists |
| `memory_bytes` | worker-family resident-memory ceiling |
| `output_bytes` | retained bytes per stdout/stderr stream |
| `process_count` | worker plus descendants |

Wall time is always enforced. CPU, memory, and descendant count are monitored
when process telemetry is available. A deployment that requires hard OS-level
Windows enforcement must attach the process group to an approved Job Object;
the supervisor’s fail-closed policy and evidence do not claim that optional
platform control was present unless recorded by the host profile.

## Cancellation

Cancellation is cooperative at the host API and forceful at the process
boundary:

1. cancellation token is set;
2. supervisor emits `cancelling`;
3. process group receives graceful termination;
4. after the grace interval, the group is killed;
5. result state becomes `cancelled`;
6. partial workspace is retained or quarantined by the scheduler policy;
7. no output is promoted.

Timeout and resource-exceeded paths use the same tree termination mechanism.

## Logs

Stdout and stderr are drained concurrently to avoid pipe deadlock. Each stream
has two representations:

- a bounded retained prefix for diagnosis;
- a SHA-256 over all bytes, including discarded bytes.

The result declares whether either retained stream was truncated. A large log
cannot exhaust host memory, and truncation cannot hide that bytes changed.

## Outputs

Outputs are inventoried only after exit code zero. Every expected output must
exist below the workspace and is hashed. Any undeclared output outside the
workspace-local temporary directory fails the job. Failed, cancelled, timed
out, or resource-exceeded jobs publish no output artifacts.

The scheduler may copy successful outputs into an immutable publication store
using their recorded hashes. It must never expose the mutable worker workspace
as a published package.

## Event sequence

A normal execution emits:

1. `admitted`;
2. `started`;
3. zero or more policy events;
4. `finished`.

Sequences are contiguous from one. Events carry nanosecond timestamps and
JSON-safe payloads. NaN, infinity, opaque Python objects, and malformed event
names are rejected by the protocol.

## Scheduler responsibilities

The supervisor intentionally does not implement organization-specific job
queues. A scheduler must provide:

- unique workspace allocation;
- concurrency limits;
- approved executable catalog;
- secret injection outside the request record;
- retention and quarantine policy;
- retry policy keyed to terminal state;
- immutable result storage;
- operator identity;
- host identity and telemetry capability;
- cleanup only after evidence capture.

## Qualification cases

At minimum test:

- successful no-output job;
- declared input/output round trip;
- changed input rejected before start;
- unapproved executable rejected;
- nonempty workspace preserved and rejected;
- nonzero child exit contained;
- wall timeout;
- pre-requested cancellation;
- asynchronous cancellation;
- CPU ceiling;
- memory ceiling;
- descendant-count ceiling;
- bounded stdout and stderr;
- missing expected output;
- undeclared output;
- worker crash;
- controller survival;
- retry in a new workspace;
- cleanup/quarantine after failure.

## Security notes

Do not approve general-purpose shells as worker executables. Do not accept a
single string command. Do not interpolate user text into argv elements that a
called tool interprets as code. Do not put credentials in request JSON,
environment evidence, or logs. Unknown plugins must not load in a certified
Worker profile.
