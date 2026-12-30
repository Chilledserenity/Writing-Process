# 0005 — Dependencies, pinning and licences

- Status: accepted (30 Dec 2026) · Spec: SEC-03, NFR-04

All versions are pinned: Python in `requirements.txt` (compiled from `requirements.in` with
`uv pip compile --universal`), JavaScript in `frontend/package-lock.json`. `npm audit` reported
0 vulnerabilities on 30 Dec 2026. No Python vulnerability scanner was run (none installed) — outstanding.

| Component | Version | Licence | Role |
|---|---|---|---|
| FastAPI / Starlette / pydantic | 0.170.4 / 1.11.2 / 2.14.4 | MIT / BSD-3 / MIT | local API |
| uvicorn | 0.58.0 | BSD-3 | server |
| pdfplumber / pdfminer.six / pypdfium2 / Pillow | 0.11.11 / 20260107 / 5.16.1 / 13.0.0 | MIT / MIT / BSD-3 or Apache-2.0 / MIT-CMU | text + geometry |
| cryptography | 51.0.1 | Apache-2.0 or BSD-3 | encrypted PDFs (via pdfminer) |
| tinytag | 2.3.4 | MIT | audio duration |
| reportlab | 5.2.0 | BSD | fixture generation only |
| pytest / httpx | 9.2.0 / 0.29.0 | MIT / BSD-3 | tests only |
| React / react-dom | 19.3.1 | MIT | UI |
| pdfjs-dist | 6.5.438 | Apache-2.0 | PDF rendering (text-layer CSS excerpt in `frontend/src/pdf-textlayer.css`) |
| Vite / Vitest / TypeScript / Playwright | 8.4.6 / 5.1.2 / 7.1.2 / 1.63.0 | MIT / MIT / Apache-2.0 / Apache-2.0 | build + tests only |
| eSpeak NG, ffmpeg | system packages | GPL-3.0 / LGPL-GPL | **fixture generation on the developer machine only**; not bundled, not needed to run |
| faster-whisper (+ CTranslate2, Whisper weights) | optional, `requirements-asr.txt` | MIT (code); weights MIT (OpenAI Whisper) | optional local speech recognition; **licences and weights source to be re-verified at install time** |

Deliberately avoided: PyMuPDF (AGPL), any telemetry/analytics package, any CDN-loaded asset.
No commitment to a paid or licensed service has been made.
