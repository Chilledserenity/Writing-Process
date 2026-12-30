/**
 * Playback / interaction state machine (spec §4.4). Pure and synchronous so every
 * transition is unit-tested. The reducer returns the next state plus an ORDERED list of
 * effects; the workspace executes them in that order.
 *
 * Invariants (asserted by tests):
 *   - at most one audible source  (narration | assistant | none)
 *   - at most one microphone consumer (sandbox | note | none)
 *   - the frozen return anchor is set once when reading is interrupted and is changed by
 *     nothing except RESUME (which consumes it) or an explicit user seek while not interrupted
 *   - nothing but an explicit PLAY/RESUME event ever starts narration
 */
export type Mode =
  | "idle" | "preparing" | "paused" | "reading" | "sandbox_listening" | "sandbox_speaking"
  | "note_recording" | "note_review" | "error";

export interface ReturnAnchor { trackId: string; timeMs: number; capturedAt: number }

export interface State {
  mode: Mode;
  returnAnchor: ReturnAnchor | null;
  sandboxOpen: boolean;        // a sandbox session exists (may be behind a note)
  audible: "none" | "narration" | "assistant";
  mic: "none" | "sandbox" | "note";
  requestSeq: number;          // bumped to invalidate in-flight AI responses
  noteFrom: "paused" | "sandbox";
  error: string | null;
}

export type Effect =
  | "PAUSE_NARRATION" | "PLAY_NARRATION" | "SEEK_TO_ANCHOR" | "STOP_ASSISTANT_AUDIO" | "CANCEL_AI_REQUESTS"
  | "STOP_MIC" | "START_MIC_SANDBOX" | "START_MIC_NOTE" | "CHECKPOINT" | "END_SANDBOX_SESSION" | "REPLAY_LAST_SENTENCE";

export type Event =
  | { type: "LOADED" } | { type: "PREPARING" }
  | { type: "PLAY" } | { type: "PAUSE" } | { type: "ENDED" }
  | { type: "ASK"; anchor: ReturnAnchor }
  | { type: "PTT_DOWN" } | { type: "PTT_UP" }
  | { type: "AI_REQUEST" } | { type: "AI_REPLY"; seq: number; speak: boolean } | { type: "AI_FAILED"; seq: number }
  | { type: "ASSISTANT_AUDIO_END" } | { type: "CANCEL" }
  | { type: "NOTE_START"; anchor: ReturnAnchor; dictate: boolean }
  | { type: "NOTE_RECORDING_STOP" }
  | { type: "NOTE_DONE"; to: "paused" | "sandbox" }
  | { type: "RESUME"; replaySentence?: boolean }
  | { type: "END_SANDBOX" }
  | { type: "FAIL"; message: string } | { type: "DISMISS_ERROR" };

export const initialState: State = {
  mode: "idle", returnAnchor: null, sandboxOpen: false, audible: "none", mic: "none", requestSeq: 0,
  noteFrom: "paused", error: null,
};

const isSandbox = (m: Mode) => m === "sandbox_listening" || m === "sandbox_speaking";
const isNote = (m: Mode) => m === "note_recording" || m === "note_review";

export function reduce(s: State, e: Event): { state: State; effects: Effect[] } {
  const fx: Effect[] = [];
  const next = (patch: Partial<State>) => ({ state: { ...s, ...patch }, effects: fx });
  const same = { state: s, effects: fx };
  switch (e.type) {
    case "PREPARING": return next({ mode: "preparing" });
    case "LOADED":    // reopening a document is ALWAYS paused (RD-03)
      return next({ mode: "paused", audible: "none", mic: "none", returnAnchor: null, sandboxOpen: false, error: null });
    case "PLAY":
      if (s.mode !== "paused") return same;     // never from sandbox/note: that is RESUME's job
      fx.push("PLAY_NARRATION");
      return next({ mode: "reading", audible: "narration", returnAnchor: null });
    case "PAUSE":
      if (s.mode !== "reading") return same;
      fx.push("PAUSE_NARRATION", "CHECKPOINT");
      return next({ mode: "paused", audible: "none" });
    case "ENDED":
      if (s.mode !== "reading") return same;
      fx.push("CHECKPOINT");
      return next({ mode: "paused", audible: "none" });
    case "ASK": {
      if (s.mode !== "reading" && s.mode !== "paused") return same;
      // Order matters: pause and freeze BEFORE any microphone can open.
      fx.push("PAUSE_NARRATION", "CHECKPOINT");
      return next({ mode: "sandbox_listening", audible: "none", sandboxOpen: true, returnAnchor: s.returnAnchor ?? e.anchor });
    }
    case "PTT_DOWN":
      if (s.mode !== "sandbox_listening" && s.mode !== "sandbox_speaking") return same;
      fx.push("STOP_ASSISTANT_AUDIO", "CANCEL_AI_REQUESTS", "START_MIC_SANDBOX");
      return next({ mode: "sandbox_listening", audible: "none", mic: "sandbox", requestSeq: s.requestSeq + 1 });
    case "PTT_UP":
      if (s.mic !== "sandbox") return same;
      fx.push("STOP_MIC");
      return next({ mic: "none" });
    case "AI_REQUEST":
      if (!isSandbox(s.mode)) return same;
      fx.push("STOP_ASSISTANT_AUDIO", "STOP_MIC");   // a held push-to-talk is released before the assistant may speak
      return next({ mode: "sandbox_speaking", audible: "none", mic: "none", requestSeq: s.requestSeq + 1 });
    case "AI_REPLY":
      if (e.seq !== s.requestSeq || s.mode !== "sandbox_speaking") return same;   // stale -> ignored
      return e.speak ? next({ audible: "assistant" }) : next({ mode: "sandbox_listening", audible: "none" });
    case "AI_FAILED":
      if (e.seq !== s.requestSeq || !isSandbox(s.mode)) return same;
      return next({ mode: "sandbox_listening", audible: "none" });   // never unsolicited playback
    case "ASSISTANT_AUDIO_END":
      if (s.mode !== "sandbox_speaking" || s.audible !== "assistant") return same;
      return next({ mode: "sandbox_listening", audible: "none" });
    case "CANCEL":   // Esc: stop microphone and assistant, stay where we are
      if (isSandbox(s.mode)) {
        fx.push("STOP_ASSISTANT_AUDIO", "CANCEL_AI_REQUESTS", "STOP_MIC");
        return next({ mode: "sandbox_listening", audible: "none", mic: "none", requestSeq: s.requestSeq + 1 });
      }
      if (s.mode === "note_recording") {
        fx.push("STOP_MIC");
        return next({ mode: "note_review", mic: "none" });
      }
      return same;
    case "NOTE_START": {
      if (isNote(s.mode) || s.mode === "idle" || s.mode === "preparing") return same;
      // Silence everything and close the sandbox microphone BEFORE the note recorder opens.
      fx.push("PAUSE_NARRATION", "STOP_ASSISTANT_AUDIO", "CANCEL_AI_REQUESTS", "STOP_MIC", "CHECKPOINT");
      if (e.dictate) fx.push("START_MIC_NOTE");
      return next({
        mode: e.dictate ? "note_recording" : "note_review", audible: "none", mic: e.dictate ? "note" : "none",
        requestSeq: s.requestSeq + 1, noteFrom: isSandbox(s.mode) ? "sandbox" : "paused",
        returnAnchor: s.returnAnchor ?? e.anchor,
      });
    }
    case "NOTE_RECORDING_STOP":
      if (s.mode !== "note_recording") return same;
      fx.push("STOP_MIC");
      return next({ mode: "note_review", mic: "none" });
    case "NOTE_DONE":
      if (!isNote(s.mode)) return same;
      fx.push("STOP_MIC");
      return next({ mode: e.to === "sandbox" && s.sandboxOpen ? "sandbox_listening" : "paused", mic: "none" });
    case "RESUME": {
      if (s.mode === "reading" || s.mode === "idle" || s.mode === "preparing") return same;
      // App-level control: stop every other sound and capture, then seek, then play.
      fx.push("STOP_ASSISTANT_AUDIO", "CANCEL_AI_REQUESTS", "STOP_MIC");
      if (s.sandboxOpen) fx.push("END_SANDBOX_SESSION");
      if (s.returnAnchor) fx.push("SEEK_TO_ANCHOR");
      if (e.replaySentence) fx.push("REPLAY_LAST_SENTENCE");
      fx.push("PLAY_NARRATION");
      return next({ mode: "reading", audible: "narration", mic: "none", sandboxOpen: false, returnAnchor: null,
                    requestSeq: s.requestSeq + 1, error: null });
    }
    case "END_SANDBOX":
      if (!isSandbox(s.mode)) return same;
      fx.push("STOP_ASSISTANT_AUDIO", "CANCEL_AI_REQUESTS", "STOP_MIC", "END_SANDBOX_SESSION");
      return next({ mode: "paused", audible: "none", mic: "none", sandboxOpen: false, requestSeq: s.requestSeq + 1 });
    case "FAIL":
      fx.push("PAUSE_NARRATION", "STOP_ASSISTANT_AUDIO", "STOP_MIC");
      return next({ mode: "error", audible: "none", mic: "none", error: e.message });
    case "DISMISS_ERROR":
      return s.mode === "error" ? next({ mode: "paused", error: null }) : same;
  }
}

/** RD-06: a spoken control instruction is recognised only when it is the WHOLE utterance. */
const RESUME_PHRASES = ["continue reading", "resume reading", "continue the reading", "resume narration",
  "continue narration", "back to the reading", "back to reading", "carry on reading"];
export function isResumeCommand(utterance: string): boolean {
  const t = utterance.toLowerCase().replace(/[^a-z ]+/g, " ").replace(/\b(please|ok|okay|now|thanks|thank you)\b/g, " ")
    .replace(/\s+/g, " ").trim();
  return RESUME_PHRASES.includes(t);
}

/** Cue lookup on the media clock: binary search over cues sorted by start (ALN-05). */
export interface CueLike { start_ms: number; end_ms: number }
export function cueAt<T extends CueLike>(cues: T[], ms: number): T | null {
  let lo = 0, hi = cues.length - 1, found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (cues[mid].start_ms <= ms) { found = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return found >= 0 && ms < cues[found].end_ms ? cues[found] : null;
}
/** Last cue that has started at or before `ms` (the "last actually spoken" passage). */
export function lastCueBefore<T extends CueLike>(cues: T[], ms: number): T | null {
  let lo = 0, hi = cues.length - 1, found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (cues[mid].start_ms <= ms) { found = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return found >= 0 ? cues[found] : null;
}

export const MODE_LABEL: Record<Mode, string> = {
  idle: "No document", preparing: "Preparing", paused: "Paused", reading: "Reading",
  sandbox_listening: "Sandbox", sandbox_speaking: "Sandbox · responding",
  note_recording: "Note · recording", note_review: "Note · review", error: "Error",
};
