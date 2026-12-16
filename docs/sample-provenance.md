# What the sample proves

The bundled waitlist is an **original, staged, offline Chromium recording**.
[Loopline](../examples/mock-waitlist/index.html) is a local mock app with
a deliberate first failure and a successful retry. It uses `demo@example.test`,
not a real account. There is no production endpoint. The form prevents navigation.
The status messages and cursor are part of the captured page, not captions pasted
onto the video. TakeFork's original example code, footage, labels and derived
clips are provided under the repository [license](../LICENSE).

[Source](../examples/sample/source.mp4): 36 s, 960 × 540, 20 fps, 720 frames,
H.264 yuv420p, no audio. SHA-256:

```text
36048b87c69b818c78972ec5cb2d77a5910d160b65661eb0b73f2c5a35ee25ea
```

| Take | Source span | Submit | First visible result | Export |
|---|---|---|---|---|
| A | [0, 14) s | 8 s | 10 s: “Couldn’t join. Try again.” | [3, 13) s, [10 s bug clip](../apps/site/assets/evidence/attempt-a.mp4) |
| B | [18, 32) s | 26 s | 28 s: “You’re on the list.” | [18, 32) s, [14 s demo](../apps/site/assets/demo.mp4) |

Intervals are half-open. A reset and pause occupy [14, 18); the final reset
and pointer movement are outside both clips. Around each submit the staged
page displays a pending indicator for two seconds. In the exported clips the
action is at local time 5 s and 8 s, respectively. Adding 2 s gives frames
at 7 s and 10 s, equivalent to source 00:10 and 00:28. See the
[report](../apps/site/assets/report.md) and [export manifest](../apps/site/assets/manifest.json).

**No model outputs.** The [capture script](../examples/capture.py) drives real
mouse clicks and keyboard input in isolated, offline Chromium. Its virtual clock
advances by 50 ms. Unchanged visual states reuse the last screenshot. It checks
the observed form → pending → outcome → reset transitions, then validates each
presentation timestamp with ffprobe. [Labels](../examples/sample/observations.json)
are hand-defined binary observations of those states every 250 ms (144 samples).
The action and reset labels last 500 ms. The error label at 10 s is 1 because
the error is visible, not because a model estimated a probability of 100%.
Each entry includes a SHA-256 of the decoded 180 × 100 grayscale observation
and a 64-bit horizontal difference hash. The [fixture manifest](../examples/sample/manifest.json)
records the observed boundaries and the authored output choices. There are no
live calls or edits. This checks the replay and export pipeline, not model accuracy.

## Reproduce the assets

Start at the repository root with the checkout installed as described in the
[README](../README.md). Developer-only dependencies:

```sh
python -m pip install -r examples/capture-requirements.txt
python -m playwright install chromium
python examples/capture.py --out scratch-waitlist
```

Alternatively set `CHROMIUM_EXECUTABLE` to a compatible Chromium executable.
FFmpeg and ffprobe must be on PATH. The capture uses libx264. The output directory
must be empty. Different font renderers, Chromium and encoder versions can change
bytes; compare timestamps and the decoded behavior, not just the digest. Review
a recapture before replacing any checked-in fixture.

To rebuild the checked-in landing proof **from the existing staged source**,
run the following in a development checkout. This refreshes tracked assets.
It requires the installed TakeFork media module and FFmpeg with libwebp.

```sh
python examples/build_proof.py
python examples/render_social.py
python tests/site/check_site.py
```

[Static page checks and hosting](../apps/site/README.md) explain the offline
browser flow. Never substitute private footage into a public asset build.

## Optional staged evaluation corpus

The canonical sample is not an accuracy test. To record separate evaluation
inputs with the same optional developer dependencies, use an empty directory
**outside** the checkout:

```sh
python examples/build_corpus.py --out ../scratch-corpus
```

The [fixture app](../examples/mock-workflows/index.html) runs offline. Real
Chromium controls receive fictional data: workshop registration, a two-row
in-memory CSV, a digest setting, a book search and a mock order without payment.
The development set uses a top bar and inline forms. A separate sidebar layout
and vertical controls are reserved for the holdout. Task semantics and some
copy are shared; this is not an independent sample of production recordings.

| Split | Recordings | Labeled outcomes | Eligible pairs | Recordings without pairs |
|---|---:|---:|---:|---:|
| development | 10 | 15 | 5 | 5 |
| holdout | 20 | 30 | 10 | 10 |

For each workflow the holdout includes a slow successful retry, reversed outcome
order, a lone success with an unrelated calendar failure, and a lone failure.
No recordings were excluded. Files are silent, 800 × 450 at 10 fps.
`manifest.json` indexes each split's `<workflow>-<case>/source.mp4` and
`labels.json`. Labels come from visible transitions checked during recording;
timestamps use source milliseconds and half-open ranges. A pair requires one
failure and one success on the same task. The clips and labels are generated
locally, not added to the repository.

Open each split's `review.html` for a separate human check before scoring.
Have another reviewer record their own labels first and log disagreements.
Generation checks presentation timestamps, not detector quality. The recipe
was exercised end to end, but independent adjudication and live evaluations
remain outstanding. Do not tune on a holdout or count fixture labels as
predictions. See [live evaluation](live-evaluation.md).
