# 0.1 preview release checklist

The implementation and release decisions are separate. A repository commit is
not a hosted launch, a package registration, or a live accuracy result.

## Verified on Linux/Chromium

See the [verification log](verification.md).

- [x] Rebuild the bundled review UI from the pinned npm lockfile.
- [x] Install the packaged app in a clean environment. Record OS, Python,
  FFmpeg and browser versions. Explicitly list untested platforms.
- [x] Replay the staged recording without a key, compare both attempts at the
  same action, and export playable demo and evidence videos plus report/manifest.
- [x] Test user correction, consent, request budget, and partial/failure states.
- [x] Check responsive landing and app, keyboard interaction, download links,
  fixture provenance, dependency notices, and the absence of secrets.
- [x] Record the walkthrough from the tested candidate.

## Before calling it a public v0.1

- [ ] Run the opt-in real Decision 2 check with a properly authorized local key
  and staged material; record coverage, charges/usage, observed errors and runtime.
- [ ] Separate development samples from a held-out, consented or staged set.
  Report event precision/recall, pair precision/coverage, reviewed and unscanned
  cases, and compared sampler performance with denominators.
- [ ] Keep automatic recommendations behind the documented evidence gates.
  Describe it as a manual-review preview if any live quality gate is unknown.
- [ ] Verify Windows and at least one Unix-like install, note browser coverage,
  and review the applicable Google terms and the bundled dependency licenses.
- [ ] Only after an explicit launch decision, publish/tag a release, publish the
  static site/package if desired, and post the launch clip. Stars are a launch
  goal, not a product-quality test.
