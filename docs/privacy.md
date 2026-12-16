# What leaves your device?

**Sample, manual review, local exports and queries do not require a Gemini key.**
The sample replays a [staged recording](sample-provenance.md) with hand-defined
labels. The [public demo](../apps/site) serves that example only. It has no
upload or key form and no analytics. Its host can still log ordinary HTTP
requests; following an external link opens that service.

## Live analysis is opt-in

TakeFork will send selected frames, your task and the checks below to Google
using your Gemini key. Frames can contain private information. Your original
video stays on this device. Review the selection before continuing.

The checks include the success cue, built-in visual questions, and any custom
questions you supply. A request may include multiple selected images for context.
The full video file, audio and original file metadata are not model inputs.
Silent video can still show names, URLs, faces, messages, keys and other secrets.
**There is no automatic redaction.**

1. Only use recordings you have permission to process. Prefer a staged reproduction.
   Close notifications and record fictional data. For confidential material,
   use manual review instead of live analysis.
2. Inspect the actual planned images and text locally. Restrict included time ranges
   to exclude sensitive sections. If an image still exposes a secret, do not send.
   Use a redacted copy or start over. A changed source, selection, task, cue,
   request budget or set of checks requires a new plan and approval.
3. Check your account's [Google terms](https://ai.google.dev/gemini-api/terms)
   and [pricing](https://ai.google.dev/gemini-api/docs/pricing) first. Free-tier
   submissions and responses may be used for product improvement and reviewed
   by people. Do not submit confidential or personal data. Google applies paid
   data-handling terms to all tiers for users in the EEA, Switzerland and UK.
   Separately, its terms require paid services to offer API clients in those
   regions. Check your eligibility and account settings. Charges and limits
   vary; a request ceiling is not a guarantee of a particular price.
4. Approve only a plan you understand. Cancellation cannot recall a request
   already sent. Deleting a local project does **not** delete data from Google.

## Local files and access

Use the local review server only on a trusted machine, bound to loopback. Do not
share its URL, expose it through a tunnel, or serve your project directory as a
website. Browser-selected files are copied to the local service; CLI recordings
are referenced at their original locations. Project data defaults to
`~/.takefork` (override with `TAKEFORK_HOME`). It can include the local source
path, a managed copy, previews, hashes, task text, observations, cached results,
edits and exports. This is ordinary local storage, not an encrypted vault.
Keep it outside shared, synced or public folders.

Use an environment-injected `GEMINI_API_KEY` or the review app's in-memory key
entry, not a shell argument, issue, captured terminal, project file or chat.
Clear it after the run. Do not record the key-entry step. Rotate exposed keys.
See the [security policy](../SECURITY.md).

Deleting a project removes its managed local data, not the original recording,
independent downloads, CLI contact sheets, exports copied elsewhere or backups.
It is not secure erasure. Inspect every video frame, report and manifest before
sharing. A silent clip can still expose private information. The staged report
includes its fictional task and expected result. For live or manual recordings,
reports omit these by default. Opt in only if appropriate using the browser
control or `--include-report-text`. Export manifests have timestamps and
content hashes, not free-form prompts. Exporting does not create a public
issue or post anything.
