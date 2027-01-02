# 0010 — A Play button beside each recording in the library

**Status:** accepted (requested by the user).

## Context

A library card had one button, "Continue reading", which opens the document paused at the most recently
used recording. To hear a particular chapter the user had to open the document and then choose the
recording from the track menu. The user asked for a Play button beside each recording.

## Decision

- Each recording on a library card has a **Play** button. It opens the PDF, selects that recording and
  starts playback without a further click.
- It plays from where that recording was last stopped ("Play · 0:20"). A recording that has no saved
  place, or was played to within two seconds of its end, plays from its start ("Play").
- "Continue reading" is unchanged.

## Relation to RD-03 (reopening is always paused)

RD-03 forbids playback that the user did not ask for: reopening or reloading a document restores the
position paused. That rule stands. The Play button is itself the user's play command, so starting
playback after it is not autoplay. The request to play is held in memory only and is used once: a
reload, "Continue reading", the part arrows of a book and a direct link all still restore paused. The
browser test for this feature ends by reloading and asserting that the audio is paused.

## Consequences

- One audio output is preserved: the library has no audio element; playback starts in the workspace.
- If the browser refuses to start playback, the existing message "Playback could not start." is shown
  and the document stays paused at the saved position.
