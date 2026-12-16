# TakeFork architecture

```mermaid
flowchart LR
    source["Original recording (read-only)"]
    cli["Typer CLI"]
    ui["Local React review UI"]
    api["Loopback Python service"]
    store["Local SQLite: runs, checks, review edits"]
    media["FFmpeg + OpenCV: timestamps, frames and rendering"]
    core["Core: attempts, comparison, queries"]
    consent{"Approve selected frames, text and request limit"}
    gemini["Gemini Decision 2"]
    out["Silent MP4s, Markdown report, portable manifest"]

    ui --> api
    cli --> store
    api --> store
    source --> media
    api --> media
    cli --> media
    media --> consent
    consent -- "Only after explicit approval" --> gemini
    gemini -- "Scores and usage" --> store
    store --> core
    core --> ui
    core --> cli
    core --> media
    media --> out
```

Sample mode uses the bundled recording and hand-labeled observations. It never
uses the Gemini branch in the diagram. Queries read stored checks and likewise
make no provider calls. Human edits are kept distinct from model decisions.
The browser can read registered assets through same-origin, opaque handles; it
does not receive arbitrary filesystem access.

`apps/site` is independent. Deploying its static files is not required to run the
Python application. The static page serves the staged proof only, provides no
API-key entry or production recording upload, and has no video-analysis server.

## Timing

Media and export ranges use integer source milliseconds and half-open ranges.
Comparison time is relative to each action anchor rather than elapsed wall time
across the whole recording. A source can contain gaps, excluded footage, and
unconfirmed observations; these are not proof of a success or failure.
