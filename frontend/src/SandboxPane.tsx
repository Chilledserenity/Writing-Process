import { useEffect, useRef, useState, type MutableRefObject } from "react";
import { api, ApiError, fmtTime } from "./api";
import { isResumeCommand } from "./controller";
import { mic } from "./mic";
import type { Ctx } from "./Workspace";

interface Msg { role: "user" | "assistant" | "error"; text: string; reply?: any }

/** Local voices only: some browsers offer network voices that would send the reply text off the machine. */
function localVoice(): SpeechSynthesisVoice | null {
  const vs = window.speechSynthesis?.getVoices?.() ?? [];
  return vs.find((v) => v.localService && v.lang.startsWith("en-GB")) ?? vs.find((v) => v.localService && v.lang.startsWith("en")) ?? null;
}

/**
 * AI sandbox. Everything shown here lives in component memory only: it is not written to
 * the notes database, to browser storage or to logs, and disappears when the session ends.
 */
export function SandboxPane({ ctx, sbSession, onAsk, say, aiAbort }: { ctx: Ctx; sbSession: any; onAsk(): void; say(m: string): void; aiAbort: MutableRefObject<AbortController | null> }) {
  const { state, dispatch, session } = ctx;
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [text, setText] = useState("");
  const [speak, setSpeak] = useState(() => localStorage.getItem("isre.speak") === "1");
  const [ttsVol, setTtsVol] = useState(() => Number(localStorage.getItem("isre.vol.assistant") ?? 1));
  const [holding, setHolding] = useState(false);
  const seqRef = useRef(0);
  const open = state.mode === "sandbox_listening" || state.mode === "sandbox_speaking";
  const busy = state.mode === "sandbox_speaking" && state.audible !== "assistant";

  useEffect(() => { if (!sbSession) setMsgs([]); }, [sbSession]);     // session ended -> dialogue is gone

  async function send(q: string) {
    q = q.trim();
    if (!q || !sbSession) return;
    setText("");
    setMsgs((m) => [...m, { role: "user", text: q }]);
    dispatch({ type: "AI_REQUEST" });
    const seq = (seqRef.current = ctx.state.requestSeq + 1);
    const ac = (aiAbort.current = new AbortController());
    try {
      const sel = ctx.selection;
      const reply = await api.post(`/api/sandbox/${sbSession.session_id}/query`,
        { text: q, selection: sel ? { tok_start: sel.tok_start, tok_end: sel.tok_end } : null }, ac.signal);
      if (ac.signal.aborted) return;
      setMsgs((m) => [...m, { role: "assistant", text: reply.text, reply }]);
      const voice = speak ? localVoice() : null;
      dispatch({ type: "AI_REPLY", seq, speak: !!voice });
      if (voice) {
        const u = new SpeechSynthesisUtterance(reply.spoken_text.replace(/^\[[^\]]*\]\s*/, "").slice(0, 600));
        u.voice = voice;
        u.volume = ttsVol;
        u.onend = u.onerror = () => dispatch({ type: "ASSISTANT_AUDIO_END" });
        window.speechSynthesis.speak(u);
      }
    } catch (e) {
      if ((e as Error).name === "AbortError" || (e as ApiError).code === "cancelled") return;
      setMsgs((m) => [...m, { role: "error", text: (e as Error).message }]);
      dispatch({ type: "AI_FAILED", seq });
    }
  }

  async function pttUp() {
    if (!holding) return;
    setHolding(false);
    dispatch({ type: "PTT_UP" });
    const blob = await ctx.micStopped();
    if (!blob || !sbSession) return;
    try {
      const { text: heard } = await api.upload(`/api/sandbox/${sbSession.session_id}/transcribe`, blob);
      if (isResumeCommand(heard)) { ctx.resume(); return; }      // app-level control, never sent to the model
      if (heard.trim()) setText(heard.trim());                    // shown for review; the user sends it
      else say("Nothing was recognised. You can type your question.");
    } catch (e) { say((e as Error).message); }
  }

  if (!open && !sbSession) {
    return (
      <div className="pane-body">
        <p className="pane-label sandbox-label">◇ AI Sandbox — temporary</p>
        <p>Pause at a passage and ask about it. Dialogue here is temporary: it is not saved and never becomes a note.</p>
        <p className="muted">{session.provider.configured ? session.provider.description : "No AI provider is configured. Reading, evidence search and notes work without one."}</p>
        <button data-testid="ask-open" onClick={onAsk} disabled={state.mode.startsWith("note")}>◇ Ask about the current passage</button>
      </div>
    );
  }
  const a = sbSession?.anchor;
  return (
    <div className="pane-body sandbox" data-testid="sandbox">
      <p className="pane-label sandbox-label">◇ AI Sandbox — temporary, not saved, not your notes</p>
      {a ? (
        <div className="anchor" data-testid="frozen-anchor">
          <span className="tag">Reading paused at {fmtTime(a.time_ms)}{a.page_label ? ` · p. ${a.page_label}` : ""}</span>
          {a.passage_text ? <blockquote>{a.passage_text}</blockquote> : <p className="muted">This position is not aligned to the text, so no passage is attached.</p>}
          {ctx.selection && <p className="muted">Your current selection will be the focus of the next question; the return point does not change.</p>}
        </div>
      ) : <p role="status">Starting session…</p>}
      <div className="msgs" aria-live="polite">
        {msgs.map((m, i) => m.role === "user" ? <div key={i} className="msg user"><span className="who">You asked</span>{m.text}</div>
          : m.role === "error" ? <div key={i} className="msg err" role="alert">{m.text}<br /><button onClick={() => send(msgs.slice(0, i).reverse().find((x) => x.role === "user")?.text ?? "")}>Retry</button></div>
          : <Reply key={i} m={m} ctx={ctx} />)}
        {busy && <div className="msg" role="status">Working… <button onClick={() => dispatch({ type: "CANCEL" })}>Cancel</button></div>}
        {state.audible === "assistant" && <div className="msg" role="status">Speaking… <button onClick={() => dispatch({ type: "CANCEL" })}>Stop speaking</button></div>}
      </div>
      <form onSubmit={(e) => { e.preventDefault(); void send(text); }}>
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} placeholder="Type a question about this passage…" aria-label="Question"
          data-testid="question" disabled={!sbSession} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(text); } }} />
        <div className="row">
          <button type="submit" className="primary" data-testid="send" disabled={!sbSession || !text.trim() || busy}>Ask</button>
          <button type="button" data-testid="ptt" disabled={!sbSession || !session.dictation.available} aria-pressed={holding}
            title={session.dictation.available ? "Hold to speak; release to transcribe locally" : "Local speech recognition is not installed; type instead"}
            onPointerDown={() => { setHolding(true); dispatch({ type: "PTT_DOWN" }); }} onPointerUp={pttUp} onPointerLeave={pttUp}
            onKeyDown={(e) => { if ((e.key === " " || e.key === "Enter") && !holding) { e.preventDefault(); setHolding(true); dispatch({ type: "PTT_DOWN" }); } }}
            onKeyUp={(e) => { if (e.key === " " || e.key === "Enter") void pttUp(); }}>
            {holding ? "● Listening — release to stop" : "🎙 Hold to talk"}
          </button>
          <label className="check"><input type="checkbox" checked={speak} onChange={(e) => { setSpeak(e.target.checked); localStorage.setItem("isre.speak", e.target.checked ? "1" : "0"); }} /> Speak replies</label>
          {speak && <label className="check">Vol <input type="range" min={0} max={1} step={0.05} value={ttsVol} aria-label="Assistant speech volume" style={{ width: "5rem" }}
            onChange={(e) => { setTtsVol(Number(e.target.value)); localStorage.setItem("isre.vol.assistant", e.target.value); }} /></label>}
        </div>
      </form>
      <div className="row">
        <button className="primary" data-testid="sandbox-resume" onClick={() => ctx.resume()}>▶ Return to narration</button>
        <button onClick={() => dispatch({ type: "END_SANDBOX" })}>End session (stay paused)</button>
        <button disabled={!msgs.length} onClick={async () => {
          if (!window.confirm("Save this AI dialogue as a separate, clearly labelled export file? It will NOT be added to your notes.")) return;
          try { const r = await api.post(`/api/sandbox/${sbSession.session_id}/export`, { acknowledge_ai_content: true }); say("AI dialogue saved separately: " + r.path); }
          catch (e) { say((e as Error).message); }
        }}>Save dialogue separately…</button>
      </div>
      {mic.consumer === "sandbox" && <p className="rec" role="status">● Microphone on (sandbox question)</p>}
    </div>
  );
}

function Reply({ m, ctx }: { m: Msg; ctx: Ctx }) {
  const r = m.reply;
  const byId = new Map<string, any>(r.citations.map((c: any) => [c.evidence_id, c]));
  const parts = m.text.split(/(\[ev\.[^\]\s]{1,80}\])/g);
  return (
    <div className="msg ai" data-testid="ai-reply">
      <span className="who">AI ({r.provider}) — not part of your notes</span>
      <div className="ai-text">{parts.map((p, i) => {
        const id = p.startsWith("[ev.") ? p.slice(1, -1) : null;
        const c = id && byId.get(id);
        if (!c) return <span key={i}>{p}</span>;
        return c.status === "verified"
          ? <button key={i} className={"cite " + (c.quote_check === "unverified_paraphrase" ? "cite-warn" : "cite-ok")} data-testid="citation"
              title={c.excerpt} onClick={() => ctx.openPassage(c)}>
              {c.quote_check === "unverified_paraphrase" ? "⚠ unverified paraphrase · " : "✓ "}{c.citation}{c.text_source === "ocr" ? " · OCR text" : ""}{c.metadata_unconfirmed ? " · metadata unconfirmed" : ""}
            </button>
          : <span key={i} className="cite cite-bad" data-testid="citation-rejected">✗ citation rejected ({c.status.replace(/_/g, " ")})</span>;
      })}</div>
      {r.warnings.length > 0 && <ul className="warnings" data-testid="warnings">{r.warnings.map((w: string, i: number) => <li key={i}>⚠ {w}</li>)}</ul>}
      {r.rejected_tool_calls.length > 0 && <p className="muted">Blocked model actions: {r.rejected_tool_calls.join(", ")}</p>}
      <p className="muted small">≈{r.usage.session_tokens} of {r.usage.session_cap} session tokens (local estimate)</p>
    </div>
  );
}
