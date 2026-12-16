# Media and sampling benchmarks

**Local measurements only, 16 December 2026.** These are not a Gemini accuracy, latency or cost claim. One staged clip is a regression fixture, not a representative test set. No external request was made; no API key is needed.

## Reproduce

After installing the local checkout and FFmpeg, run from the repository root:

```sh
python tests/test_media_benchmark.py
python -m pytest -q tests/test_media.py
```

The script makes a fresh temporary workspace for each pass, times with a monotonic clock and emits JSON. It prepares real JPEGs and serializes the *initial* Google Decisions request bodies in memory, including overlap and questions. It never sends those bodies. Each stage is measured once, then repeated seven times with the same source. “First” is the first invocation per stage in one Python process; it is **not** an uncached filesystem measurement. Warm p50 is the median and p95 is nearest-rank, the maximum of these seven observations.

- **Input:** [staged waitlist capture](../examples/sample/source.mp4), SHA-256 `36048b87c69b818c78972ec5cb2d77a5910d160b65661eb0b73f2c5a35ee25ea`, H.264, 960 × 540 at 20 fps, 36 seconds, silent. The sample uses fictional data and [hand labels](../examples/sample/manifest.json).
- **Environment:** Debian 13 x86-64, AMD EPYC 9V74 host, nine logical processors visible, approximately 9.7 GiB visible RAM. Python 3.12.16, FFmpeg/ffprobe 7.1.6, OpenCV 4.14.0, NumPy 2.5.5. Software decoding and libx264. No network time.
- **Plans:** `adaptive-jpeg-v1` vs a fixed 1 Hz control; same source, task, success cue, model identifier (`gemini-decision-2`), seven default questions and 60-request cap. The adaptive pass computes grayscale global and tiled differences at up to 4 Hz, retains short-term changes and periodic context, and prepares optional refinement candidates. The uniform control has no separate refinement pool.

| Local stage | First | Warm p50 | Warm p95 |
| --- | ---: | ---: | ---: |
| Probe and decode first preview JPEG | 220 ms | 165 ms | 221 ms |
| Prepare adaptive frame plan and serialize initial requests | 906 ms | 749 ms | 846 ms |
| Prepare uniform 1 Hz plan and serialize initial requests | 376 ms | 446 ms | 513 ms |
| Re-encode, probe, hash and save both clips, manifest and report | 1,099 ms | 1,104 ms | 1,298 ms |

| Planned inputs, not provider traffic | Adaptive | Uniform 1 Hz |
| --- | ---: | ---: |
| Primary frame timestamps | 32 | 36 |
| Images including look-back context | 39 | 42 |
| Initial requests prepared | 8 | 7 |
| Serialized initial body bytes | 2,057,350 | 2,223,222 |
| Optional 4 Hz refinement candidates (not in initial requests) | 112 | 0 |
| Labeled action/outcome timestamps included exactly | 4/4 | 4/4 |
| Unscanned milliseconds at plan time | 0 | 0 |
| Outbound requests / bytes | 0 / 0 | 0 / 0 |

**Result:** adaptive used 11.1% fewer primary frames and 7.1% fewer images counting overlapping context. It needed one more planned request and more local preparation time. The proposed 30% reduction was **not met** on this fixture. Whether refinement improves accuracy or adds cost is unknown. Both methods retained 8, 10, 26 and 28 seconds; **retaining an image is not detecting an event**. The render produced a 14.000 s clean clip from [18,32) and a 10.000 s evidence clip from [3,13). The tests verify start/end image similarity, full decode, absence of audio, relative links and unchanged source hash.

## Remaining evaluation

- The JPEG timing is not browser startup or time to the first useful interactive result. Use a browser trace to measure startup and paired playback drift separately.
- No live Gemini response, billed tokens, paid latency, live precision, recall, review rate, false-positive rate or comparison against native-video requests was measured here. A timeout can be billable. Never infer cost from the serialized byte count. A native-video test would send different content and requires separate explicit approval and confirmed endpoint support.
- Before a live quality claim, use a labeled development set and an independent holdout across five workflows. Measure correct event type and task within ±1 second, with one-to-one matching. Count missed covered events separately from unscanned ones, but include both in overall recall. Report brief events and tiny text separately, with ambiguous labels reviewed by a second person. Do not treat a zero denominator as a pass.
- Rerun the same passages and detector definitions under identical budgets. Record actual requests, images, bytes, tokens, mode, machine, network, time to first usable result and total p50/p95. Separate cold and warm runs, analysis and rendering. Report counts and errors even if the tradeoff is unfavorable.
