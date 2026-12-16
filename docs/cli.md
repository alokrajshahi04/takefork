# TakeFork command reference

Start with the [checkout installation](../README.md#try-it-without-a-key). Use `takefork --help` or `takefork COMMAND --help` to see defaults. The equivalent module invocation is `python -m takefork`. Examples use fictional data.

## Local workspace

`TAKEFORK_HOME` defaults to `~/.takefork`. Choose a **private local folder** before running commands. Don't point it at source control, shared storage or a public web root. CLI-selected originals are referenced, not moved. A file opened through the browser is copied locally. The local database stores filenames, task text, media metadata, observations, corrections, cached decisions and analysis checkpoints. It isn't encrypted.

Project names accept 1–96 ASCII letters, digits, hyphens, underscores or dots and start with a letter or digit. Commands can also address the opaque ID that appears in the review API. Reuse the original source and project name to use an existing project. A different recording requires another project.

```sh
takefork doctor
takefork sample --project sample
takefork review sample
```

- **doctor** checks for FFmpeg with the libx264 encoder, ffprobe, the staged recording and the bundled UI. Key presence is reported, not its value or validity. Nothing is sent.
- **sample** creates a hand-labeled replay or reopens an existing replay without resetting its edits. A fresh name gives a second copy. The sample is never sent to a provider. To evaluate the staged *video* with live inference, register `examples/sample/source.mp4` as an ordinary source under another name.
- **review [PROJECT]** serves a local tab on a free IPv4 loopback port and prints the URL. Omit PROJECT to open the project picker. `--no-browser` skips the automatic tab; `--port 7920` selects a fixed port if free. Don't expose the listener to other machines. Stop it with Ctrl+C after saving downloads.
- **relink PROJECT PATH** verifies the original SHA-256 digest and updates a missing or moved source reference. It refuses a different file. Run `takefork relink trial ./moved-recording.mp4` and reopen the project.

## Analyse with consent

Example: omit an unrelated gap before describing the repeated action. Times are **start-inclusive and end-exclusive**. Each `--include START:END` contributes one ordered, non-overlapping range. No flag means the whole video.

```sh
takefork analyse recording.mp4 --project trial --task "Join the waitlist" --success "Confirmation of joining" --include 0s:14s --include 18s:32s --max-requests 20 --plan-only --preview-dir ./private-preview --json
```

Change those ranges for your own source. `--plan-only` does not contact Google. Read `private-preview/index.html` locally. It contains **actual, potentially sensitive** base and possible refinement images. Use a new destination; delete it yourself afterwards. The JSON includes the full plan hash. A plan is not a price quote. It lists the detector text, scope, provider, checks, hard request ceiling and any known unscanned intervals. Review the contact sheet and the entire scope again if any setting changes.

To proceed interactively with the same scope, supply your own `GEMINI_API_KEY` through a private environment, then run:

```sh
takefork analyse recording.mp4 --project trial --task "Join the waitlist" --success "Confirmation of joining" --include 0s:14s --include 18s:32s --max-requests 20
```

Read the plan, then confirm at the prompt. Refusal sends no frames. Piping input isn't consent. Neither `--json` nor key presence authorizes a request.

| Option | Behavior |
| --- | --- |
| `--task`, `--success` | Required text describing the repeated action and an observable success cue. Don't include personal data or credentials. |
| `--max-requests N` | 1–60 per job, default 60. Counts retries and refinements. A timeout can still cost money. |
| `--plan-only` | Prepare a local plan without sending. Cannot be combined with `--allow-send`. |
| `--preview-dir PATH` | Write a private contact sheet and JPEGs. Use with `--plan-only` first. |
| `--approve-plan HASH` | Require the exact full SHA-256 hash from the approved preflight. Does not itself authorize sending. |
| `--allow-send` | Explicit non-interactive authorization. Requires an explicit `--max-requests` too. For scripts, **also pin** the reviewed hash with `--approve-plan`. |
| `--resume` | Reuse the same project, source, plan settings, cap and prior run checkpoint, including calls already spent. Requires consent. Doesn't reset a spent budget. |
| `--detectors PATH` | Add validated YAML questions. These scores are queryable; they cannot override outcome policy. |
| `--json` | Emit plan JSON in plan-only mode, or final run status, usage, unscanned ranges, observations and review in analysis mode. Progress is on stderr. |

Do not send unauthorized footage. No automatic redaction is performed. [Data handling, terms and deletion](privacy.md) apply. For a separately gated test that uses only the staged source see [OpenCode verification](opencode-live-test.md).

If a run stops, read its status, errors, request count and **unscanned** spans. A missing key or a permission failure is not a negative result. You can review locally or explicitly approve a retry. `--resume` is for a saved, matching checkpoint; a changed scope or exhausted budget needs a fresh reviewed run. Local projects and successful cached observations survive closing the UI; live job IDs and contact-sheet handles do not. Never assume a timed-out request was free.

### Custom checks

See [examples/checks.yaml](../examples/checks.yaml):

```yaml
version: 1
detectors:
  confirmation_visible:
    question: "Is a confirmation of joining visible in the designated frame?"
    threshold: 0.85
```

Add `--detectors examples/checks.yaml` to both preflight and the approved command. A new question can require paid reasoning even for previously scanned frames. The declared threshold does not convert a missing observation to a negative. Filter stored scores explicitly:

```sh
takefork query trial --where "confirmation_visible >= 0.85" --format json
```

## Query locally

```sh
takefork query sample --where "error >= 0.85 AND waiting < 0.30" --before 5s --after 3s --format json
takefork query sample --where "(success >= 0.85 OR error >= 0.85) AND waiting < 0.30" --format text
```

- Predicates compare an identifier against a decimal from 0 to 1 with `=`, `==`, `!=`, `<`, `<=`, `>` or `>=`. Parentheses are allowed. AND binds more tightly than OR. Neither Python nor SQL is evaluated.
- Conditions in a conjunction must match **at the same source timestamp**. Missing scores are unknown. Only true matches are returned. An entirely unscored detector is an error, not a hidden request.
- Durations use explicit units: `250ms`, `2.5s`, `1m`, `1h`. Use non-negative, whole-millisecond values. Padding is clamped to included spans; intersecting results are merged without crossing excluded gaps.
- JSON is the default. Each result includes `start_ms`, `end_ms`, `run_id` and `matches` with source `timestamp_ms` and the contributing scores. A valid query with no matches prints `[]` and succeeds.
- On the unedited staged project, the first example's first matching frame is **10000 ms** with `error: 1.0` and `waiting: 0.0`. These are hand labels, not live model confidence.

## Export reviewed clips

```sh
takefork export trial --demo --evidence --report --out ./takefork-output
```

Choose `--demo`, `--evidence` or both. There must be a corresponding selection in the review. Use the local interface to preview exact ranges, correct markers and mark a take manually if necessary. The CLI prints each source interval to stderr and requests approval. In unattended use, `--confirm` asserts you reviewed the current ranges. **Evidence also requires `--approve-evidence`.** These flags are not a substitute for watching the clips.

A new directory is safest. Existing files aren't silently overwritten. A successful export prints the portable manifest as JSON on stdout and writes `manifest.json` plus selected silent clips. `--report` adds a Markdown report with relative links. Live and manual reports omit free-form task text by default. Use `--include-report-text` only if the task and expected result are safe to share. Staged reports use fictional wording. Check all files for private content before sending them anywhere.

Browser downloads are separate files: keep the folder structure shown in the manifest (for example `evidence/attempt-a.mp4`) to preserve report links. A CLI export maintains that structure for you.

## Exit status

| Code | Meaning |
| --- | --- |
| 0 | Success, including a valid empty query or a declined interactive send |
| 2 | Invalid input or missing non-interactive authorization |
| 3 | Unavailable dependency, local resource or credential |
| 4 | Incomplete or blocked analysis; inspect errors and unscanned ranges |
| 5 | Review, reapproval, source recovery or selection required |
| 6 | Export or render failure |
