# Run one real Gemini smoke test with OpenCode

Copy the prompt below into OpenCode **in your TakeFork checkout**. The first
phase needs no API key. Keep the key out of chat, command arguments, files and
terminal history. After reviewing the plan, supply the key privately to the
approved verifier process as `GEMINI_API_KEY` using your local secret manager.
If you cannot isolate the key from the agent, execute the final command yourself
in a separate trusted terminal and share only its sanitized result.

The test sends **only the staged waitlist** to Google's Decisions endpoint as
selected silent JPEGs, timestamps, a task, success cue and visual questions.
It can cost money. A 20-request cap is **not** a dollar cap. Review
[pricing](https://aistudio.google.com/docs/pricing#gemini-decision-2),
[terms](https://ai.google.dev/gemini-api/terms) and [what leaves the device](privacy.md).
Do not use personal or confidential material.

## Prompt

```text
Verify TakeFork's Gemini Decision 2 integration. Do not edit code, commit, push,
deploy, register a package or contact anyone. Do not request, print, inspect,
log or persist my API key. Do not dump environment variables, request headers,
payloads, image bytes or raw provider errors. Never put a key in a command.

Phase 1: local only. From the checked-out TakeFork repository, note the commit
and OS. Use Python 3.12, uv, FFmpeg with libx264 and ffprobe. Keep credentials
out of setup and tests. Use an isolated environment. Install the locked checkout
with "uv sync --frozen --python 3.12" if needed, then run:
  uv run --no-sync takefork doctor
  uv run --no-sync python -m pytest -q tests/test_provider_contract.py tests/test_provider_smoke.py tests/test_provider_integration.py
  uv run --no-sync python -m takefork.providers.verify --max-requests 20

Check that these are the repository's modules. The tests use mock transport;
do not present them as a successful Gemini run. The last command must show
mode=local_plan_only and requests_sent=0. Inspect examples/sample/source.mp4
locally: 36 seconds, fictional waitlist only. Its SHA-256 must be
36048b87c69b818c78972ec5cb2d77a5910d160b65661eb0b73f2c5a35ee25ea.
Stop on a mismatch, missing dependency, failed test or unverifiable source.

Tell me the exact plan hash, task, cue, checks, frame counts, initial requests,
refinement reserve, unscanned ranges and hard cap. Explain Google data use and
possible charges, including timeouts. Ask me to approve THIS plan once and to
make GEMINI_API_KEY available privately for that invocation only. Wait for
my explicit approval. If there is no key or approval, report LIVE UNVERIFIED.

Phase 2: only if approved. Replace HASH with the exact approved plan_hash;
it is not a credential. Run this ONCE, do not loop or rerun:
  uv run --no-sync python -m takefork.providers.verify --max-requests 20 --allow-send --approve-plan HASH

No other paid calls, extra agents, other recordings or models, and no fallbacks.
20 requests total including retries and refinements. A stale hash requires a
fresh preview and approval. A timeout may be billable. Do not try to fix a
failure by increasing limits, switching models, changing the fixture, or
replacing live scores with replay data.

Report the exit code and sanitized JSON findings. Separate offline checks,
real provider result and uncertainties. Compare estimated actions at 8 s and
26 s, error onset at 10 s, success at 28 s, and proposed divergence at +2 s
against the reference (±1 s). Is manual review required? Give observed events,
pair, coverage gaps, model and versions, request and image counts, body bytes,
input tokens and estimated paid cost (unknown if unavailable), timings, local
query counts, and whether the keyless rerun used zero calls with identical
observations. List only sanitized error codes. Never claim general accuracy
from this workflow. If blocked or partial, stop and explain what I can safely
check next. Leave my checkout unchanged.
```

See [live evaluation](live-evaluation.md) for the exit codes and limits. This
verifier uses a fresh, in-memory score cache. It **does not** save a project
or grant approval to run `takefork analyse` afterwards.
