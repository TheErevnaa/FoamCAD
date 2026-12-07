# Security and Confidentiality

## Trust boundaries

FoamCAD spans interactive GUI code, the pure App/facade layer, FoamCAD and
OCCT, isolated workers, plugins, project files, runtime packages, authoring
packages, external products, installers, and evidence archives. Crossing a
boundary requires validation and an explicit contract.

## Mutation authority

All FoamCAD-owned mutation goes through the typed Facade. GUI commands,
study drivers, agents, CLI tools, and workers do not manipulate FoamCAD objects
through an alternate product path. Native upstream edits are observed,
journaled, reconciled, and may invalidate semantic state.

The App layer forbids arbitrary process launch and shell execution. Host-side
worker code owns process creation and accepts argv arrays only.

## Worker policy

Certified Worker profiles:

- load only approved modules;
- do not load GUI code;
- do not expose an unrestricted Python console;
- use an approved executable catalog;
- operate below approved project and temporary roots;
- verify declared input bytes;
- enforce wall timeout;
- monitor declared resource limits;
- capture bounded logs;
- terminate process families;
- publish only declared verified outputs;
- quarantine failures;
- preserve controller availability.

Unknown plugins do not participate silently in certified worker execution.

## Plugin and extension governance

An approved extension record identifies:

- extension name and version;
- publisher;
- package digest;
- license;
- requested permissions;
- compatible FoamCAD versions;
- capability registrations;
- schema registrations;
- worker eligibility;
- review authority and expiry.

Missing or expired approval makes an extension unavailable in certified mode.
Developer mode may load additional extensions but must mark evidence
non-promotable.

## Runtime and authoring packages

A runtime package contains the minimum immutable geometry and semantic contract
needed downstream. It must not include FoamCAD authoring documents, feature
history, source STEP/IGES/BREP files, customer filenames, recovery files,
credentials, or developer paths unless the contract explicitly requires and
the confidentiality authority approves them.

An authoring package may contain design history and is therefore classified
and transferred separately. It is never substituted for the runtime package.

## Confidentiality audit

The audit scans:

- authoring-format suffixes in runtime packages;
- secret/customer-sensitive filename patterns;
- private-key headers;
- credential assignments;
- Windows developer/source paths;
- UNC paths;
- unreadable files.

Findings store path, severity, file digest, and a safe description. Matched
secret bytes are never copied into logs or evidence.

## Credentials

Do not store signing certificates, tokens, passwords, private keys, or product
credentials in:

- source control;
- project files;
- worker requests;
- evidence JSON;
- diagnostic bundles;
- command lines;
- persistent general-purpose environment files.

Use the approved secret provider at execution time. Record only secret
identifier, authority, and non-secret outcome.

## Threat scenarios

| Threat | Control | Residual evidence |
|---|---|---|
| malicious project triggers command | typed Facade, safe formula parser, confirmation | security tests |
| worker escapes project root | relative-path validation, resolved-root check | worker campaign |
| child survives cancellation | process-group termination | timeout/crash campaign |
| plugin mutates unnoticed | extension manifest, observer, reconciliation | plugin review |
| stale semantic name publishes | review state and publication blockers | semantic corpus |
| bundle byte replaced | manifest SHA-256 before mutation | lifecycle campaign |
| unsigned binary substituted | Authenticode and timestamp verification | signature evidence |
| authoring history leaks | package separation and confidentiality scan | confidentiality audit |
| secret printed by scanner | signatures only; no matched byte echo | audit tests |
| evidence edited | record/index/seal/archive digests | offline verification |

## Formal review

Executable scans and tests do not replace formal review. Security authority
reviews threat boundaries, residual risks, extension policy, worker controls,
diagnostic redaction, installer behavior, and incident procedure. Approval
binds the exact candidate digest and expires according to policy.

## Incident procedure

1. Stop promotion and preserve affected artifacts.
2. Revoke or isolate compromised credentials.
3. Record hashes, environment, time, and reporter.
4. Avoid executing suspect binaries on additional hosts.
5. Determine candidate/evidence dependencies and invalidate downstream nodes.
6. Patch on a new revision.
7. repeat affected campaigns plus required regression.
8. obtain fresh approvals for the new candidate digest.
9. retain the failed evidence for audit; do not rewrite it.

## Known limitations

Static scanning is signature-based and cannot prove absence of confidential
content. OS-level hard CPU/memory enforcement may depend on deployment-specific
Job Object or container support. Formal penetration testing and organizational
incident response remain external activities.
