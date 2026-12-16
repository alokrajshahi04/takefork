# License inventory

TakeFork's original source and staged example assets are released under
[Apache 2.0](../LICENSE). The recording depicts a fictional local application;
see [sample provenance](sample-provenance.md). No production footage is included.

The shipped review UI bundles React, React DOM and Scheduler (MIT), Lucide
(ISC), and self-hosted Inter and DM Mono (SIL Open Font License 1.1). Retain
their notices with the bundle. Build tools and test browsers are not distributed as
part of TakeFork. See `apps/review/package-lock.json` for the npm dependency graph
and `src/takefork/_ui/THIRD_PARTY.txt` for bundled notices.

The static landing page self-hosts DM Sans and DM Mono under SIL Open Font License 1.1.
The original font notices are in [DM Sans](../apps/site/assets/fonts/OFL-DM-Sans.txt)
and [DM Mono](../apps/site/assets/fonts/OFL-DM-Mono.txt).

The Python wheel installs or resolves its dependencies separately. Direct
runtime dependency licenses, from their pinned distributions:

| Component | License |
| --- | --- |
| FastAPI, Pydantic, PyYAML, Typer | MIT |
| HTTPX, Uvicorn | BSD 3-Clause |
| NumPy | BSD 3-Clause and notices for included components |
| opencv-python-headless | Apache 2.0 with third-party notices in its wheel |

See `uv.lock`, `requirements.lock` and the installed distributions' license
files for transitive dependencies and platform-specific notices. FFmpeg and
ffprobe are external system prerequisites, not bundled; their license depends
on how the user obtained and built them. Google Gemini is a separately operated
service governed by Google's applicable terms, not by TakeFork's license.
