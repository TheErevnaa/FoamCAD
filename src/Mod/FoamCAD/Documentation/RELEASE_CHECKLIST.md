# FC11 release checklist

Automated evidence is necessary but does not replace named approvals.

- Build Standard, Full, and Worker profiles from a clean pinned baseline.
- Run the pure suite and every stage/research check; inspect their own `[FAIL]`
  accounting rather than relying only on FoamCAD script exit codes.
- Generate the relocatable bundle and pass its moved-path smoke test.
- Exercise clean install, upgrade, rollback, uninstall, and schema migration on
  supported Windows versions without overwriting user data.
- Generate `foamcad-sbom.cdx.json` and the source/license compliance report.
- Attach corresponding-source revision and complete license/notice texts.
- Obtain formal open-source licensing and security approvals.
- Sign executable artifacts using SHA-256 and an HTTPS timestamp service, then
  verify the signatures on a clean machine.
- Run the full beta corpus three times and meet every mandatory semantic-safety
  target. Record corpus coverage; do not equate a smoke subset with the corpus.
- Freeze RG6 thresholds only after all required performance dimensions exist,
  then pass them on the defined model classes.
- Reproduce the general CAD, imported direct-edit, external CFD, internal CFD,
  parametric study, package export, and agent reference journeys.
- Record the upstream-update rehearsal ADR and remaining regression count.
- Review `CERTIFIED_SCOPE.md` against the capability matrix so research,
  post-V1, inherited, and uncertified functions are labelled accurately.
