# Production closure control

The closure controller turns the release requirements into a durable execution
campaign. It coordinates work; it does not replace clean hosts, external
products, certificates, reviewers, or release authorities.

## Safety properties

Every campaign is bound to one candidate ID, source revision, policy digest,
and immutable task graph. A snapshot from another campaign cannot be loaded.
Every state change advances a generation and appends a hash-chained journal
entry. Operators can use an expected generation to prevent lost updates.

Tasks move through pending, ready, leased, running, and terminal states. A
worker cannot lease a task until every dependency passed. Leases are exclusive,
bounded by time, tied to the worker environment, and protected by a nonce.
Expired leases become retries only when policy permits and attempts remain.

A task cannot pass merely because its command returned zero. It must carry all
required evidence formats. Each receipt is bound to the candidate and source
revision and must attest a clean source and real environment. External tasks
reject local receipts. This prevents test doubles from becoming release proof.

Invalidating an upstream result clears its receipts and propagates through all
descendants. Active tasks must first stop; invalidation never races a worker.

## Compiled policy

`Resources/closure-control-policy.json` is the portable expansion of the
Hardened-V1 policy. It contains 170 tasks and their topological order. The unit
suite regenerates the policy in memory and compares it byte-for-value with the
shipped JSON, so the Python implementation and clean-host contract cannot
silently diverge.

The default graph includes:

- a clean source, matrix, toolchain, lineage, and baseline seal;
- Standard, Full, and Worker builds on two independent Windows hosts;
- unit, corpus, GUI, parity, viewport, performance, repetition, and soak work;
- relocatable staging, ZIP, NSIS, reproducibility, signing, trust, and moved paths;
- thirty Windows lifecycle cells;
- twenty-seven forced-recovery cells;
- thirty migration cells for the default predecessor and fixture policy;
- SBOM, notices, corresponding source, threat, confidentiality, extensions, and licensing;
- tutorials and ten operational rehearsals;
- three package-export journeys in the final integration stage;
- finding closure, six approvals, archive seal, and promotion lock.

## Controller workflow

Create a campaign from a committed revision:

```text
python Distribution/closure_control.py init \
  --store D:\release\campaign-1 \
  --candidate rc-1 \
  --revision <full-commit>
```

Inspect ready work and required capabilities:

```text
python Distribution/closure_control.py list \
  --store D:\release\campaign-1 \
  --state ready
```

Lease a task only after measuring the worker environment:

```text
python Distribution/closure_control.py lease \
  --store D:\release\campaign-1 \
  --task baseline-source \
  --worker lab-a \
  --environment-sha256 <digest> \
  --nonce-sha256 <random-digest> \
  --capability git
```

Start using the returned lease digest. Attach verified receipts before passing
the task. Use `fail --retry` only when the task policy allows failure retries.
Use `block` when authority or infrastructure is genuinely unavailable.

`status` reports state counts and gates. `progress` adds weighted completion,
blockers, ownership, and the remaining critical path. `metrics` reports attempt
durations, failures, expiries, actors, and event cadence. `audit` verifies the
snapshot, journal, content-addressed attachments, and campaign binding.

## Offline workers

Request bundles are deterministic ZIP files containing a campaign, one task,
one lease, one shell-free recipe, optional inputs, and a digested member
manifest. Member names are checked for absolute paths, drive prefixes,
traversal, duplicates, member limits, and total expanded size.

Inspect a bundle before allocating a workspace:

```text
python Distribution/closure_worker.py inspect --bundle request.zip
```

Execute with an explicit tool allowlist:

```text
python Distribution/closure_worker.py run \
  --bundle request.zip \
  --output D:\worker\run-1 \
  --tool python=C:\Python311\python.exe \
  --tool cmake=C:\Tools\cmake.exe
```

Recipes contain argument arrays, never shell strings. Executables must resolve
through the allowlist. The worker strips credential-bearing environment
variables, disables user Python packages, bounds stdout and stderr, enforces
timeouts, terminates process groups, hashes logs, and inventories expected
artifacts without following symlinks.

The execution record is still only an observation. A trusted importer or
authority must validate the resulting domain artifact and create the receipt.

## Worker custody

Registered workers carry a digested identity, platform, architecture,
capabilities, tool digests, workspace root, clean-boot claim, and external-lab
claim. Heartbeats are rejected when stale, contradictory, overloaded,
low on disk, quarantined, or bound to another identity.

Workspaces move through active, completed, or quarantine custody. Failed work
is preserved rather than deleted. Each workspace carries a lease marker and an
inventory of file sizes and hashes. Symlinks make the custody audit fail.

## Existing evidence

Completed repetitions and soak results should be imported, not rerun merely to
populate the controller. Import verifies the registered artifact envelope,
embedded revision and candidate when required, age, release decision, producer,
environment, external status, and clean-source status.

The importer refuses template-only, open, incomplete, blocked, stale, dirty,
simulated, wrong-revision, wrong-candidate, unverified, or failing artifacts.

## Reconciliation

Disconnected labs may return independently advanced snapshots. Reconciliation
is three-way against a common base. Disjoint task and receipt changes can be
combined. Different changes to the same task, different content under one
receipt ID, missing receipt references, or active leases are conflicts.
Reconciliation emits a report; it never silently chooses a branch.

## External boundary

The controller intentionally leaves these actions external:

- provisioning and proving clean independent hosts;
- the installed build that executes the package-export journeys;
- certificate custody and timestamp-service access;
- Windows image, privilege, GPU, and fault-injection laboratories;
- security, confidentiality, extension, licensing, product, support, QA, and release approvals.

Automation may validate these records but cannot impersonate their authorities.

## Recovery

The current snapshot and append-only journal are separate files. On load, the
journal tail must name the current snapshot digest and generation. Every journal
entry binds the prior entry, prior snapshot, new snapshot, and event-chain head.

The lock file is created exclusively and includes an unpredictable nonce. A
stale lock is never removed automatically; explicit recovery moves it into
quarantine and records its digest. This preserves evidence of interrupted
operators and avoids two processes believing they own the campaign.

## Promotion

Promotion remains downstream of every required campaign. The final task needs
a passing candidate assembly, closed findings, six independent approvals, a
sealed and signed archive, and an explicit release-authority action. Changing
the source, policy, installer, certificate, corpus, or external product identity
must invalidate the affected task and all dependent work before promotion.

