# Contributing

Run the checks described in the README from a clean checkout. Keep offline
tests reproducible without an API key, and mark real-provider tests opt-in.
A contribution that changes outcome detection should include at least one
negative case; unsure footage should remain available for manual review.

Use the staged sample or footage you are authorized to redistribute. Document
capture provenance and label synthetic scores separately from provider
observations. Do not add production endpoints, credentials, private recordings,
or personal information to fixtures.

Rebuild the checked-in review UI from `apps/review` when changing its source.
Use the repository's root install instructions to test the packaged UI and
public sample before proposing a release.
