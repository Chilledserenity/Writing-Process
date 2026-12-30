# Security and privacy

Scope: a single-user tool on the researcher's own computer. This describes what the code does and how
each claim was checked. "Tested" means an automated test in this repository exercises it; anything
else is marked.

## What leaves the computer

| Situation | Network traffic |
|---|---|
| Default configuration (`ISRE_PROVIDER=none`) | None. The UI loads no remote scripts, fonts or analytics (CSP `default-src 'self'; connect-src 'self'`; static check in `tests/test_security.py`). The test suite runs under a socket guard that fails on any non-loopback connection. |
| `ISRE_PROVIDER=mock` | None. The mock contains no model. |
| `openai_compatible` with a loopback URL (a model server on the same machine) | Loopback only. |
| `openai_compatible` with any other URL = **cloud** | Only when `ISRE_CLOUD_OPT_IN=yes` **and** the per-session disclosure is acknowledged. Sent: the question, the passage at the reading position, excerpts returned by the four evidence tools, and citation metadata (author/title/year/page). **Never sent:** PDF or audio files, file paths, hashes, notes, microphone audio. *Not run against a real provider.* |
| Optional `faster_whisper` | First use downloads model weights from Hugging Face. Recognition itself is local. *Not run.* |

The application cannot promise what a cloud provider retains; the disclosure says so.

## Local attack surface (SEC-01)

- Binds to `127.0.0.1` only; there is no option to change the host.
- Every request: `Host` must be a loopback name (DNS-rebinding defence); a present `Origin` must equal
  the application's own origin; `Sec-Fetch-Site: cross-site|same-site` is refused on `/api`.
- Every state-changing request needs the random per-process `X-ISRE-Token`, obtainable only by a
  same-origin read of `/api/session`. No CORS headers are emitted, so other sites cannot read it.
- Files are reachable only through opaque IDs of registered documents/tracks. Registration resolves
  symlinks and requires the real path to be inside a folder the user approved; traversal, symlink
  escape, whole-drive roots and the application's own data folder are refused. Only PDF, audio and
  transcript extensions are listed or accepted.
- PDF.js runs with scripting disabled by default and no annotation/link layer is rendered, so embedded
  links and scripts are inert. PDF text, metadata and model output are treated as untrusted data.
- Response headers: strict CSP, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `Cross-Origin-Resource-Policy: same-origin`, `Cache-Control: no-store` on API responses.

## Secrets

- The provider key is read from the environment (or the git-ignored `.env`) at call time, backend only.
  It is not written to either database, backups, logs, `/api/session` or `/api/diagnostics` (tested).
- A password for an encrypted PDF is held in memory for the extraction job only (tested).
- `.gitignore` excludes `.env`, databases, data folders and all PDFs/audio outside `fixtures/`.

## Model containment (SEC-04, BND-01/03)

See `docs/decisions/0003-three-stores-boundary.md`. In short: four read-only tools scoped to the
session's evidence scope; unknown tools and out-of-scope evidence IDs are rejected and surfaced;
citations and quotations are verified against the stored source text; tool results are wrapped as
untrusted document content; the model has no note, file, shell, network or playback capability.

## Logs and diagnostics

Request logging is off. Application logs carry job status and error codes, not document text,
questions, replies, notes or paths (tested with sentinels). `/api/diagnostics` returns counts,
integrity status and whether a key is present — never the key or any content.

## Microphone

Only on an explicit press (push-to-talk) or explicit "dictate note". A single gate allows one
consumer; the stream is closed on release. There is no wake word or background listening. Dictation
audio is discarded after transcription unless "keep the recording" is ticked for that note.

## Known gaps

- No packet-level network capture was performed; the evidence is the in-process socket guard, the
  CSP and a static scan of the UI sources.
- No dependency vulnerability scan for Python packages (only `npm audit`).
- The databases are not encrypted at rest; protection relies on the Windows user account and disk
  encryption (e.g. BitLocker). Backups are plain SQLite files.
- Other software running as the same user can read the data folder and call the loopback API if it
  first reads the token from `/api/session` with a matching `Host` header. Defending against local
  malware is out of scope.
- A real cloud/voice provider path has never been exercised; treat it as untested before sending
  unpublished material, and check the provider's retention terms and any institutional rules first.
- Not executed on Windows: path handling (drive letters, UNC paths, case-insensitivity, junctions)
  is written for it but unverified.
