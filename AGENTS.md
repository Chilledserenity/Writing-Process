# Interactive Scholarly Reading Environment — agent instructions

Read `PROJECT_SPEC.md` in full before implementing; it is the master contract. Begin with WP0–WP2, then independent WP3–WP5 work as feasible. Do not repeat the requirements interview or stop at a design plan. Use fixture data and mock provider adapters if real inputs are missing. Record decisions, implementation progress, commands, real test outcomes and outstanding blockers in `docs/decisions/` and `docs/PROGRESS.md`.

## Non-negotiable boundaries
- Source files remain local and read-only; no bulk copies or uploads. Never commit actual documents, audio, notes, databases, credentials or private paths.
- The AI sandbox is ephemeral by default and separate from the user-authored corpus. Model tools are read-only, with no note-write, arbitrary filesystem or playback-control authority. Explicit user note mode only; preserve original transcription and revisions.
- Maintain frozen reading anchor, one audio output and one microphone consumer; resume exact original position. Show alignment uncertainty rather than inventing cues.
- Exhaustive lexical retrieval enumerates all occurrences, not top-k. Systematic conceptual search processes all planned units and reports failures and limitations. Never claim semantic completeness.
- Cloud off by default. Ask before paid services, user-content transfer, publication, destructive operations, wider network exposure or consequential licence commitments. Never bypass permissions.

## Engineering workflow
- Time-box OpenReader feasibility, record evidence, and fall back as specified. Pin and review dependencies and weights. Use small modular changes, tests and reproducible Windows-oriented setup instructions; document actual execution platform.
- Before any new test command is established, choose and document it in README. Run relevant unit, integration and end-to-end tests, plus `git diff --check` when Git is available. Distinguish mock, fixture and real-provider results. Never mark an unrun test as passed.
- No automatic model summaries, conceptual links or AI rewriting of user notes. Do not alter the specification without a recorded decision and user approval for changes to mandatory requirements.
- Continue unblocked work if a real sample, network, GPU or credential is unavailable. Ask only for a necessary input or approval; do not solicit routine implementation preferences.
