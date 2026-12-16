# TakeFork local review

This React + TypeScript UI belongs to the loopback Python service, not the public site.
The checked-in bundle under `src/takefork/_ui` is what `takefork review` actually serves.
No Node runtime, CDN, internet connection, or Gemini key is required to review the staged sample.

## Rebuild and run

Install the Python project and FFmpeg using the root README. With the project's Python environment active, in this directory:

```sh
npm ci
npm run build
takefork review --no-browser
```

Open the printed loopback URL, not the HTML file. The service authenticates the browser session and verifies the origin and a per-session token on writes. If you installed a non-editable wheel, rebuild/reinstall it after changing the bundle. Commit source, lockfile and generated assets together. The build also collects the bundled third-party notices.

## Browser integration test

```sh
npx playwright install chromium
npm test
```

This launches a private temporary TakeFork workspace on a spare loopback port, strips known Gemini environment credentials, and blocks analysis requests and browser traffic outside the local server. It tests the actual staged recording, synchronization and keyboard controls, mobile widths, still-frame fallback, evidence preview and consent, MP4 downloads, report links and hashes, edits and undo. It imports a second working copy to exercise the local sampling plan, exclusion gaps, manual recovery, project reopening and deletion. The source must remain byte-identical. No analysis is sent; this is not an accuracy test.

- `TAKEFORK_BROWSER`: optional path to a Chromium-compatible browser executable. Use installed Chrome if the local browser lacks H.264 decoding.
- `TAKEFORK_PYTHON`: optional Python executable with the project installed, used for `python -m takefork` instead of `takefork` on PATH.
- For a locked checkout with uv, run `uv run --no-sync npm test` after the root environment is synced.

## Source map

- `app.tsx` handles the session, project lifecycle, progress events and job controls.
- `start.tsx` handles import, scope, local preview, disclosure and consent. The provider key is never persisted by the UI.
- `review.tsx` and `clock.ts` implement the player, aligned comparison, review timeline and inspector. The left source drives the shared clock; the right source follows the same action offset.
- `dialogs.tsx` edits through revision-checked commands and previews evidence before export. The Python service owns scoring, provenance, output ranges and rendering.

