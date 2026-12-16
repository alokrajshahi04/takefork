# TakeFork public landing page

Static production files, no build step, account, model client or upload.
From the repository root:

```sh
python -m http.server 4173 --bind 127.0.0.1 --directory apps/site
```

Open <http://127.0.0.1:4173/>. No need to run TakeFork for the landing page.
Both result posters are real frames from the [staged sample](../../docs/sample-provenance.md).
Clicking Compare loads the two local MP4s, seeks to one second before each
submit, then pauses on their first differing outcome. The clips are loaded
as same-origin blobs so hosts without HTTP byte-range support work. Direct
downloads still serve the original MP4s. The report, portable manifest and
both videos are actual output of `takefork.media.export_bundle`.

## Browser check

Install [capture requirements](../../examples/capture-requirements.txt) in a
development environment and use Chromium with H.264 support. Set
`CHROMIUM_EXECUTABLE` if using an existing compatible browser. You also need
ffprobe. From the repository root:

```sh
python tests/site/check_site.py --screenshots /tmp/takefork-screens
```

Omit `--screenshots` to avoid writing images. The script starts a temporary
loopback server with the site's actual content security policy. It exercises
the keyboard comparison on mobile and desktop, alignment, pause, scrubbing,
full frames, replay, both exports, source clocks, report, downloads and
clipboard. It checks disabled JavaScript, blocked videos, reduced motion,
a throttled connection, social card dimensions, local assets, same-page IDs,
repository target files and outgoing request origins. It does not call GitHub
or any external service.

**Cold lab sample, not field data.** On 2026-12-16, headless Chromium
158.0.8127.0 on Linux, 390 × 844 CSS pixels, fresh context, 100 ms simulated
latency and 200,000 bytes/s download: 1,411 ms through page load, both poster
decodes and two animation frames; 239,628 initial transfer bytes (including
headers); observed layout shift 0.00061; 3,450 bytes gzip JavaScript. No clip
request before interaction. On unthrottled loopback the two playback clocks
differed by at most 0.1 ms at the sampled animation frames (99 mobile and
100 desktop observations). This measures media time, not physical display
synchronization. All five layouts passed at 360, 390, 768, 1280 and 1440 px.
A single lab run is not a mobile p75, Safari, Edge, physical-device or
real-world network measurement.

## Before any future launch

Serve only **this directory**, never a local review workspace. Use the
`_headers` policy or an equivalent host configuration. Retain self-hosted
font notices. The canonical and Open Graph URLs currently point to the project
repository and tracked social image. If publishing under another canonical
address, update that metadata and its test together. Recheck every live URL,
copy command, and clip on the actual static host. No public site was deployed
as part of building these files.
