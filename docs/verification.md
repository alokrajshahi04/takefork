# 0.1.0a1 verification

Checked on December 16, 2026 on Linux x86-64 with CPython 3.12.16, Node 24.24.0,
FFmpeg 7.1.6 and Chromium 158. No real Gemini keys or requests were used.

| Check | Result |
| --- | --- |
| Clean packaged Python install | Passed with a frozen lock and a primed dependency cache; sample media and review bundle are in the installed wheel |
| Python formatting and types | Ruff checks, Ruff formatting check and mypy passed |
| Python tests | 166 passed; one upstream Starlette TestClient deprecation warning |
| Pinned review build | TypeScript check passed, and rebuilt bundle assets matched the checked-in SHA-256 hashes |
| Installed review app in Chromium | Passed: sample replay, edits and undo, pair and trim, disclosure/exclusions, manual import and review, reopen/delete, actual downloads |
| Shared-clock proof | In one instrumented local Chromium run: 246 ms to first ready sample and 0.1 ms max HTML video clock drift across 102 observations; not a device-wide guarantee |
| CLI outside the checkout | Doctor, sample, query and export passed. Source hash unchanged. H.264 exports decode; demo 14.000 seconds, failure 10.000 seconds, no audio, relative report link resolves |
| Static proof in Chromium | Passed at 360, 390, 768, 1280 and 1440 px; sampled keyboard replay stops at source 10 s and 28 s, downloads work, both posters remain with JavaScript disabled |
| Provider verifier, local plan only | Passed with zero requests sent. Mocked request/response and paid-approval boundaries are covered by tests |

**Not verified:** actual Gemini account access, response shape on a real paid
request, live timing/usage/accuracy, independently human-reviewed holdout
labels, or Windows/macOS installation and real mobile Safari/Chrome devices.
Use this as a manual-review preview, and inspect every recommendation.

The reproducible [sample and synthetic corpus](sample-provenance.md) are not
live provider results. See [benchmarks](benchmarks.md), [release gates](release-checklist.md)
and the [opt-in OpenCode test](opencode-live-test.md).
