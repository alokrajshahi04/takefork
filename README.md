# TakeFork

**One screen recording in. A clean demo and a bug clip out.** Line up two attempts at the same action, see where the results diverged, then save the parts worth keeping.

[![Two staged waitlist attempts at +2 seconds. The first failed; the retry worked.](apps/site/assets/social.png)](examples/sample/source.mp4)

[Original 36 s recording](examples/sample/source.mp4) · [Clean demo, 14 s](apps/site/assets/demo.mp4) · [Bug clip, 10 s](apps/site/assets/evidence/attempt-a.mp4) · [Report](apps/site/assets/report.md) · [Manifest](apps/site/assets/manifest.json)

**Keep a QA handoff together.** A raw bug recording is useful for context. TakeFork adds a clean comparison take, precise source timestamps, and a report whose local clip links survive sharing as one optional ZIP. It does not diagnose the cause.

**Manual-review preview.** The example above is a real recording of a fictional local form, replayed with [hand labels](docs/sample-provenance.md). It isn't a Gemini result. Automatic analysis uses an optional Gemini Decision 2 adapter. Its live accuracy, real account usage and latency remain unverified. Inspect every proposed take.

## Try it without a key

You need Git, Python **3.11+** (tested on 3.12), and **FFmpeg 5+** with `ffprobe` and the `libx264` encoder on PATH. Install from this checkout, not an unverified package registry entry. Installation downloads dependencies; the sample, manual review, local queries and export then run offline. The review app is already bundled. No Node server is needed.

### Linux / macOS

A Linux checkout was tested with Python 3.12 and FFmpeg 7.1. macOS is unverified. On Debian or Ubuntu, install the system prerequisites first with `sudo apt install git python3 python3-venv ffmpeg`, and check `python3 --version`.

```sh
git clone https://github.com/alokrajshahi04/takefork.git
cd takefork
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
python -m pip install --no-deps .
takefork doctor
takefork sample --project sample
takefork review sample
```

### Windows PowerShell

Windows 11 installation is **unverified**. Install Python and FFmpeg with the prerequisites above. In PowerShell, check `py --version`, `ffmpeg -version` and `ffprobe -version` first.

```powershell
git clone https://github.com/alokrajshahi04/takefork.git
cd takefork
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.lock
python -m pip install --no-deps .
takefork doctor
takefork sample --project sample
takefork review sample
```

If script activation is disabled, skip it and use `.\.venv\Scripts\python.exe` and `.\.venv\Scripts\takefork.exe` instead of `python` and `takefork`. Don't relax your system's execution policy for this.

### What to look for

1. In the local tab, play the clean take, then choose **Show the cut take**. The same submit action occurs at **00:08** and **00:26** in the source. Both results appear two seconds after their own action.
2. Check the original timestamps, correct a marker or change a decision. You can undo edits. The source stays untouched.
3. Preview the exact export ranges. The initial sample gives a demo from **00:18–00:32** and separate evidence from **00:03–00:13**. Evidence requires its own confirmation. Both videos are silent. Select **Also bundle selected files as one ZIP** for a portable handoff; inspect the clips and report before sharing.
4. Keep the terminal open until downloads finish. Stop the local server with Ctrl+C. Reopening a project keeps its edits. For a fresh copy, give `sample` a different project name.

Run this after stopping the server (or in another activated terminal). It searches existing observations, without sending anything:

```sh
takefork query sample --where "error >= 0.85 AND waiting < 0.30" --before 5s --after 3s --format json
```

The first matching hand label is at **10000 ms**. For a ready-to-share directory with correct relative links, preview the ranges, then export from the same project:

```sh
takefork export sample --demo --evidence --report --out ./takefork-output
```

## Your own recording

Run `takefork review` and open one local MP4 or WebM (up to 15 minutes, 2 GiB and 3840 × 2160, including portrait). The file opens straight into playback. Scrub to each boundary and choose **Set in** and **Set out**; then choose **Keep as demo** or **Save evidence**. Add a **Sync point** at the same action in both takes to unlock an aligned comparison. No API key is needed. Choose one repeated task with a clearly visible ending. The app can't infer a backend cause, verify a click, read an audio track or reliably catch every brief toast. A spinner alone is not proof of failure.

**Before enabling Gemini:** use only footage you are allowed to send. Review the actual outgoing JPEGs, included spans, visible success cue, questions and request limit. Only those selected images and analysis text go to Google, using your account. No full video or audio is sent. There is no automatic redaction. Free-tier input may be used to improve Google products. A timeout may still incur charges. Read [privacy and deletion](docs/privacy.md) first.

Set `GEMINI_API_KEY` through a private process environment or use the app's masked in-memory field. Never put a key in a command, repository, issue or screenshot. The following preflight only prepares local images. Use a new, private directory and delete it afterwards:

```sh
takefork analyse recording.mp4 --project trial --task "Join the waitlist" --success "Confirmation of joining" --max-requests 20 --plan-only --preview-dir ./private-preview --json
```

Inspect `private-preview/index.html`. Omit `--plan-only` and `--preview-dir` to run interactively after a consent prompt. The [CLI guide](docs/cli.md) explains exclusions, custom YAML checks, exact plan-hash approval, budgeted retries, local filtering, export and recovery.

## Deployment boundary

The full product is a **local desktop workflow**, not a Cloudflare Pages or Workers deployment. The browser needs the loopback Python service, native FFmpeg/ffprobe, and the local SQLite/media workspace. The default server assumes one trusted person on their own computer; exposing its port would not create safe account isolation. A static marketing site can run on Pages, but a hosted editor would require a separately designed authenticated media service with per-user storage, quotas and deletion. No Cloudflare host or remote rendering path has been tested.

## Evidence and development

- [What is measured](docs/benchmarks.md): real frame selection and rendering on the staged recording. Adaptive selection retained all four labeled timestamps here but missed the 30% frame-reduction target. This is not a live detection benchmark.
- [Verification results](docs/verification.md) · [Live evaluation](docs/live-evaluation.md) · [Opt-in OpenCode verification](docs/opencode-live-test.md) · [Release gates and known gaps](docs/release-checklist.md)
- [Architecture](docs/architecture.md) · [Design decisions and limits](docs/decisions.md) · [Static demo site](apps/site) · [Example custom check](examples/checks.yaml)

For development, use Python 3.12, [uv](https://docs.astral.sh/uv/), FFmpeg, Node 24 and npm. From the checkout:

```sh
uv sync --locked
uv run --no-sync ruff check src tests
uv run --no-sync ruff format --check src tests
uv run --no-sync mypy src/takefork
uv run --no-sync pytest -q
cd apps/review
npm ci
npm run build
npx playwright install chromium
uv run --no-sync npm test
```

No Gemini key is needed for these checks. UI builds refresh `src/takefork/_ui`; reinstall a non-editable Python package to pick up changes. The public site is a separate static proof, not a hosted analysis service. Nothing is posted automatically.

[Report a reproducible recording case](.github/ISSUE_TEMPLATE/recording-case.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Apache 2.0](LICENSE) · [Third-party notices](docs/licenses.md)
