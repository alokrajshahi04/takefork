# Security and private recordings

Please do **not** post API keys, original recordings, identifying filenames,
screenshots with personal data, or unredacted request/response logs in a public
issue. Use GitHub's private vulnerability-reporting option if it is available for
this repository; otherwise contact a maintainer privately. Use the staged
sample or a minimal fictional reproduction when possible.

Treat the local review server as a single-user, loopback-only application.
Do not expose it through a tunnel, reverse proxy, or public web server.
The static landing page is separate and does not need a Gemini key.

For provider tests, set the key in the process environment. Never put it in a
command line, URL, test fixture, or commit. Rotate it if it is exposed.
