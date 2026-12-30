import { describe, expect, it } from "vitest";
import { cueAt, initialState, isResumeCommand, lastCueBefore, reduce, type Event, type State } from "./controller";

const A = { trackId: "t", timeMs: 12345, capturedAt: 1 };
function run(events: Event[], start: State = initialState) {
  let s = start;
  const trace: { e: string; fx: string[]; s: State }[] = [];
  for (const e of events) {
    const r = reduce(s, e);
    s = r.state;
    trace.push({ e: e.type, fx: r.effects, s });
    // global invariants after EVERY transition
    expect(["none", "narration", "assistant"]).toContain(s.audible);
    if (s.audible === "narration") expect(s.mode).toBe("reading");
    if (s.mic === "sandbox") expect(s.mode).toBe("sandbox_listening");
    if (s.mic === "note") expect(s.mode).toBe("note_recording");
    if (s.mic !== "none") expect(s.audible).toBe("none");
  }
  return { s, trace };
}

describe("state machine", () => {
  it("opens paused, never playing", () => {
    expect(run([{ type: "LOADED" }]).s.mode).toBe("paused");
  });

  it("ASK pauses and freezes the anchor before any microphone opens", () => {
    const { s, trace } = run([{ type: "LOADED" }, { type: "PLAY" }, { type: "ASK", anchor: A }]);
    expect(s.mode).toBe("sandbox_listening");
    expect(s.returnAnchor).toEqual(A);
    expect(trace[2].fx[0]).toBe("PAUSE_NARRATION");
    expect(trace[2].fx).not.toContain("START_MIC_SANDBOX");
    expect(s.mic).toBe("none");
  });

  it("keeps the first frozen anchor through follow-ups, notes and a second ASK", () => {
    const other = { trackId: "t", timeMs: 99999, capturedAt: 2 };
    const { s } = run([{ type: "LOADED" }, { type: "PLAY" }, { type: "ASK", anchor: A }, { type: "AI_REQUEST" },
      { type: "AI_REPLY", seq: 1, speak: false }, { type: "NOTE_START", anchor: other, dictate: false },
      { type: "NOTE_DONE", to: "sandbox" }, { type: "AI_REQUEST" }]);
    expect(s.returnAnchor).toEqual(A);
  });

  it("RESUME stops other audio and capture, then seeks, then plays — in that order", () => {
    const { s, trace } = run([{ type: "LOADED" }, { type: "PLAY" }, { type: "ASK", anchor: A }, { type: "AI_REQUEST" },
      { type: "AI_REPLY", seq: 1, speak: true }, { type: "RESUME" }]);
    const fx = trace.at(-1)!.fx;
    expect(fx.indexOf("STOP_ASSISTANT_AUDIO")).toBeLessThan(fx.indexOf("SEEK_TO_ANCHOR"));
    expect(fx.indexOf("STOP_MIC")).toBeLessThan(fx.indexOf("SEEK_TO_ANCHOR"));
    expect(fx.indexOf("SEEK_TO_ANCHOR")).toBeLessThan(fx.indexOf("PLAY_NARRATION"));
    expect(fx).toContain("END_SANDBOX_SESSION");
    expect(s.mode).toBe("reading");
    expect(s.sandboxOpen).toBe(false);
  });

  it("ignores stale AI replies and never resumes playback on failure", () => {
    const base = run([{ type: "LOADED" }, { type: "PLAY" }, { type: "ASK", anchor: A }, { type: "AI_REQUEST" }]).s;
    const cancelled = reduce(base, { type: "CANCEL" }).state;
    const stale = reduce(cancelled, { type: "AI_REPLY", seq: base.requestSeq, speak: true });
    expect(stale.state).toBe(cancelled);
    const failed = reduce(base, { type: "AI_FAILED", seq: base.requestSeq });
    expect(failed.state.mode).toBe("sandbox_listening");
    expect(failed.effects).not.toContain("PLAY_NARRATION");
  });

  it("NOTE from sandbox cancels the assistant and closes the sandbox mic before the note mic", () => {
    const base = run([{ type: "LOADED" }, { type: "PLAY" }, { type: "ASK", anchor: A }, { type: "PTT_DOWN" }]).s;
    expect(base.mic).toBe("sandbox");
    const r = reduce(base, { type: "NOTE_START", anchor: A, dictate: true });
    expect(r.effects.indexOf("STOP_MIC")).toBeLessThan(r.effects.indexOf("START_MIC_NOTE"));
    expect(r.effects).toContain("CANCEL_AI_REQUESTS");
    expect(r.state.mic).toBe("note");
    expect(r.state.noteFrom).toBe("sandbox");
  });

  it("after a note the user may stay paused or return to the sandbox; nothing auto-plays", () => {
    const base = run([{ type: "LOADED" }, { type: "PLAY" }, { type: "ASK", anchor: A }, { type: "NOTE_START", anchor: A, dictate: false }]).s;
    for (const to of ["paused", "sandbox"] as const) {
      const r = reduce(base, { type: "NOTE_DONE", to });
      expect(r.effects).not.toContain("PLAY_NARRATION");
      expect(r.state.mode).toBe(to === "sandbox" ? "sandbox_listening" : "paused");
      expect(r.state.returnAnchor).toEqual(A);
    }
  });

  it("PLAY is refused inside sandbox and note modes (only RESUME leaves them)", () => {
    const sb = run([{ type: "LOADED" }, { type: "ASK", anchor: A }]).s;
    expect(reduce(sb, { type: "PLAY" }).state).toBe(sb);
    const nt = reduce(sb, { type: "NOTE_START", anchor: A, dictate: true }).state;
    expect(reduce(nt, { type: "PLAY" }).state).toBe(nt);
  });

  it("Esc stops microphone and assistant without leaving the mode", () => {
    const sp = run([{ type: "LOADED" }, { type: "ASK", anchor: A }, { type: "AI_REQUEST" }, { type: "AI_REPLY", seq: 1, speak: true }]).s;
    const r = reduce(sp, { type: "CANCEL" });
    expect(r.state.mode).toBe("sandbox_listening");
    expect(r.effects).toEqual(expect.arrayContaining(["STOP_ASSISTANT_AUDIO", "STOP_MIC", "CANCEL_AI_REQUESTS"]));
  });

  it("random event storms never violate the single-audio / single-microphone invariants", () => {
    const pool: Event[] = [{ type: "PLAY" }, { type: "PAUSE" }, { type: "ASK", anchor: A }, { type: "PTT_DOWN" }, { type: "PTT_UP" },
      { type: "AI_REQUEST" }, { type: "AI_REPLY", seq: 1, speak: true }, { type: "AI_REPLY", seq: 3, speak: true },
      { type: "AI_FAILED", seq: 2 }, { type: "ASSISTANT_AUDIO_END" }, { type: "CANCEL" },
      { type: "NOTE_START", anchor: A, dictate: true }, { type: "NOTE_START", anchor: A, dictate: false },
      { type: "NOTE_RECORDING_STOP" }, { type: "NOTE_DONE", to: "paused" }, { type: "NOTE_DONE", to: "sandbox" },
      { type: "RESUME" }, { type: "END_SANDBOX" }, { type: "ENDED" }, { type: "FAIL", message: "x" }, { type: "DISMISS_ERROR" }];
    let seed = 42;
    const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
    const seq: Event[] = [{ type: "LOADED" }];
    for (let i = 0; i < 5000; i++) seq.push(pool[Math.floor(rnd() * pool.length)]);
    run(seq);   // invariants are asserted inside run()
  });
});

describe("spoken resume command", () => {
  it("accepts only a whole-utterance control phrase", () => {
    expect(isResumeCommand("Continue reading.")).toBe(true);
    expect(isResumeCommand("OK, resume reading please")).toBe(true);
    expect(isResumeCommand("The argument must continue past this point")).toBe(false);
    expect(isResumeCommand("Does he continue reading Hegel this way?")).toBe(false);
    expect(isResumeCommand("continue")).toBe(false);
  });
});

describe("cue lookup", () => {
  const cues = [{ start_ms: 0, end_ms: 1000 }, { start_ms: 1300, end_ms: 2000 }, { start_ms: 9000, end_ms: 9500 }];
  it("finds the active cue and returns null inside gaps (no invented highlight)", () => {
    expect(cueAt(cues, 500)).toBe(cues[0]);
    expect(cueAt(cues, 1100)).toBeNull();
    expect(cueAt(cues, 5000)).toBeNull();
    expect(cueAt(cues, 9499)).toBe(cues[2]);
    expect(cueAt([], 10)).toBeNull();
  });
  it("finds the last spoken cue for the anchor", () => {
    expect(lastCueBefore(cues, 5000)).toBe(cues[1]);
    expect(lastCueBefore(cues, 0)).toBe(cues[0]);
  });
});
