# Live evaluation and release gates

**Status, 16 December 2026: manual-review preview.** The offline transport
suite and local sample planning were exercised. No real Gemini request was
sent in this verification environment. Live media acceptance, score quality,
latency, token usage, cost and the holdout gates remain **unverified**.
Nothing below treats mock responses or hand labels as model performance.

## One workflow, two kinds of evidence

| Staged 36 s waitlist | Offline replay / authored labels | Live Decision 2 |
|---|---|---|
| Source | [Original fictional UI](sample-provenance.md) | Same SHA-256 required |
| Take A | Estimated submit reference 8 s, visible error 10 s | Not run |
| Take B | Submit reference 26 s, visible success 28 s | Not run |
| Aligned results | +2 s from each submit | Not run |
| Exports | [18,32) s demo, [3,13) s evidence | Not evaluated by the live smoke test |
| Provider traffic | 0 requests; no key required | Not run; usage, timing and cost unknown |
| Accuracy or release verdict | Not applicable to replay | No claim |

A dry preview of this fixture prepared 32 primary adaptive timestamps in 8
initial requests; 112 additional times were **candidates**, not uploads. At
a ceiling of 20 requests, 4 slots are reserved during base planning. The
uniform 1 Hz control prepared 36 timestamps in 7 requests. Neither had a
known unscanned interval. Both retained 8, 10, 26 and 28 seconds. Retaining a
timestamp does not mean the model recognized the event. See [local benchmarks](benchmarks.md)
for body sizes, overlaps and the **missed** 30% frame-reduction target.

### Reproduce safely

In the installed checkout (see [README](../README.md)), with FFmpeg and
ffprobe on PATH, these commands need **no key**:

```sh
python -m pytest -q tests/test_provider_contract.py tests/test_provider_smoke.py tests/test_provider_integration.py
python -m takefork.providers.verify --max-requests 20
python -m takefork.providers.verify --variant uniform --max-requests 20
```

The tests block real HTTP and use generated test responses. They exercise
permission, rate limit, temporary server, malformed response, timeout,
cancellation, resume, cache and usage cases. The preview verifies the source
against the label manifest, decodes the video, then prints the approved scope
and fingerprint without transmitting any media. Review the actual sample,
times, task, checks, [privacy disclosure](privacy.md), billing account and
provider terms first. The [OpenCode prompt](opencode-live-test.md) separates
testing, approval and a single real run.

Only after approval, make `GEMINI_API_KEY` available privately in the process
environment. Substitute the adaptive preview's `plan_hash` for `HASH` below.
This is an **opt-in, potentially billable** invocation, not a test-suite step:

```sh
python -m takefork.providers.verify --max-requests 20 --allow-send --approve-plan HASH
```

The cap includes retries. The command accepts no personal media path and does
not load sample observations. It evaluates **unedited** results against
[labels](../examples/sample/manifest.json), runs three local queries where
scores exist, and tries an identical, keyless replay from an ephemeral local
cache after a complete run. It does not persist scores between invocations:
**running the command again starts a new budget**. A uniform comparison
needs a separate approval, its own hash, and `--variant uniform` on both
commands. Never authorize one run by reusing another variant's approval.

| Exit | Meaning |
|---|---|
| 0 | A local preview was printed **or**, in live mode only, this staged check passed. Check `mode`. |
| 2 | Invalid input, changed preview, missing approval flag or source mismatch. No approval bypass. |
| 3 | Credential, dependency or provider blocker. Inspect the sanitized error code. |
| 4 | Partial coverage or unavailable answers. Do not infer “no error” from missing data. |
| 5 | Transport completed but event, pair, timing, cache or usage check needs review. |

A passing staged live check requires the two expected outcomes and action
anchors within ±1 s, the proposed pair and divergence within ±1 s, no false
successes, complete token reporting and identical observations with zero
additional calls. The pair's `confirmed` flag remains false until a human
chooses it. A pass is neither a holdout result nor permission to share clips.

## Contract and interpretation

- The adapter uses `POST https://generativelanguage.googleapis.com/v1beta/decisions`,
  `gemini-decision-2`, and a header-only key. The [Decisions guide](https://aistudio.google.com/docs/decisions-api)
  describes typed questions on ordered media. TakeFork uses at most six
  timestamped JPEGs per six-second window, including look-back context,
  and binds every check to its frame. The seven built-ins plus up to 24
  custom checks give at most 186 questions. This is **not** a transcription
  service. `answers[key].noul` is P(yes); `confidence` is independent.
  Reject invalid scores rather than interpreting them as zero.
- An initial rejected key stops the queue before parallel dispatch.
  Concurrency is at most two. A 429 or temporary 5xx can be retried twice
  with jitter within the ceiling. Long Retry-After values stop the run rather
  than retry early. The connect timeout is 10 s; read, write and pool
  timeouts are 35 s each, not a guaranteed wall-clock deadline. Late responses
  after cancellation are discarded. Calls and submitted image/body counts
  include retried dispatches; they are not proof of network delivery.
- `total_input_tokens` is known only if every call returned usage.
  `observed_input_tokens` can be a lower bound when answers are missing.
  Partial usage, a timeout or an absent field is **not** a zero-cost run.
  The dated standard [paid rate](https://aistudio.google.com/docs/pricing#gemini-decision-2)
  used by the adapter is USD 0.10 per million input tokens as of 16 December
  2026. At that rate 100,000 input tokens would cost USD 0.01. This is
  arithmetic, not an estimate for a particular recording. Confirm the current
  rate, access and [terms](https://ai.google.dev/gemini-api/terms) for your
  project. Unpaid submissions may be used for product improvement.
- No native video, audio, metadata, key in the URL, proxy redirect or remote
  cache is required. Tiny text or events between sampled frames can be
  missed. This version does not send unreviewed crops or automatically
  escalate resolution. Inspect the source manually when uncertain.

## Development set: timestamp coverage only

The [staged workflow generator](../examples/build_corpus.py) produced 10
development recordings (15 labeled outcomes, 5 eligible pairs) and an
alternate-layout holdout (20 recordings, 30 outcomes, 10 eligible pairs,
10 recordings without a pair). These are scripted UI transitions, not an
independent human adjudication. For each split, use `review.html` to review
the recordings before reading the labels. Never use production checkout data.

Only the **development** split was used for this sampling diagnostic:
133.5 s across ten recordings, a 60-request cap per plan, no refinement
dispatch, no provider calls. A timestamp is counted as “within 1 s” only
when it is at or after onset and before the labeled attempt ends.

| Planned inputs | Adaptive | Uniform 1 Hz |
|---|---:|---:|
| Primary timestamps | 110 | 139 |
| Images including look-back | 130 | 159 |
| Initial request bodies prepared | 30 | 30 |
| Exact action timestamp retained | 4/15 | 1/15 |
| Exact first result timestamp retained | 5/15 | 3/15 |
| Result sampled within 1 s | 15/15 | 15/15 |
| Known unscanned time at planning | 0 ms | 0 ms |

The adaptive plan used 18.2% fewer images including context, **below** the 30%
target. Most exact transition instants were not sampled. These counts do not
measure recognition, event recall or how many frames a refined run will send.
No holdout inference or parameter tuning was performed.

To reproduce, install the [capture prerequisites](sample-provenance.md#reproduce-the-assets)
and choose a new, empty directory outside the checkout:

```sh
python examples/build_corpus.py --out ../scratch-corpus
python tests/test_provider_coverage.py ../scratch-corpus
```

## Before publishing a quality claim

1. Freeze the source hashes and labels before any live calls. Use at least
   10 development and 20 separate staged or consented holdout recordings
   across form submission, file import, settings save, search and a mock
   checkout, with at least ten eligible pairs and five negative recordings.
   Hold out independent interface variants. Mark unknowns, brief events,
   tiny text and exclusions. Label task, action and outcome times, usable
   ranges and pair identities; have a second reviewer adjudicate ambiguous
   cases. A tuned-on holdout becomes development data.
2. Score unedited runs using `takefork.core.evaluation.evaluate_many` on
   `(labels, review, unscanned)` triples. Match task and outcome one-to-one
   within ±1 s. Count correct / predicted for precision and correct /
   labeled for recall. Report missed covered and unscanned events separately;
   both lower overall recall. Show review counts, false successes and raw
   denominators. An empty denominator is unknown. Never combine replay with
   live data.
3. Targets, **not results**: error precision ≥90%, error recall ≥80%, pair
   precision ≥90% with at least 10 proposed pairs, eligible-pair coverage
   ≥70%. Any silent success on a known failure blocks automatic recommendation
   for that case. Keep the manual-review label until the evidence supports more.
4. Compare adaptive and fixed 1 Hz plans on identical recordings and budgets.
   A native-video experiment is **not** enabled by this adapter or authorized
   by an image approval. If separately reviewed and approved in a research
   harness, use only short staged, silent windows, the same model and questions
   where possible, and do not assign a window-level answer an exact frame time.
   Report misses on brief events and small text separately.
5. Record date, machine, network, model and sampler versions, durations and
   clip counts. Separate preparation, first usable result, inference, local
   warm cache and render time; publish cold/warm p50 and p95 with sample sizes.
   Count all requests, submitted images including overlap and retries, body
   bytes, input tokens, estimated paid cost and false positives. Report the
   actual difference from uniform even if it misses 30% fewer submitted images
   or loses more than 5 percentage points of recall.
