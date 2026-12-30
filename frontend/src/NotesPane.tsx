import { useCallback, useEffect, useRef, useState } from "react";
import { api, download } from "./api";
import { mic } from "./mic";
import type { Ctx } from "./Workspace";

const PROV = [["own_observation", "My observation"], ["source_quotation", "Quotation from a source"], ["external_ai_excerpt", "AI-generated excerpt (not my words)"]];

interface Editing { id: string | null; text: string; original: string | null; inputKind: "typed" | "dictation"; provenance: string; quotation: string; tags: string; existing: boolean; audioRef: string | null }
const blank = (): Editing => ({ id: null, text: "", original: null, inputKind: "typed", provenance: "own_observation", quotation: "", tags: "", existing: false, audioRef: null });

/**
 * My Notes. The only way text gets into the research corpus: the researcher types or
 * dictates it here and saves it. Nothing from the sandbox is ever inserted automatically.
 * Dictation is transcription only; the raw transcript is kept beside any correction.
 */
export function NotesPane({ ctx, say, active }: { ctx: Ctx; say(m: string): void; active: boolean }) {
  const { state, dispatch, doc, session } = ctx;
  const [notes, setNotes] = useState<any[]>([]);
  const [q, setQ] = useState("");
  const [scope, setScope] = useState<"doc" | "all">("doc");
  const [tag, setTag] = useState("");
  const [allTags, setAllTags] = useState<string[]>([]);
  const [ed, setEd] = useState<Editing>(blank);
  const [live, setLive] = useState("");
  const [retain, setRetain] = useState(false);
  const [history, setHistory] = useState<any | null>(null);
  const [withAi, setWithAi] = useState(false);
  const E = useRef(ed);
  E.current = ed;
  const saveTimer = useRef(0);
  const creating = useRef<Promise<string> | null>(null);
  const inNote = state.mode === "note_recording" || state.mode === "note_review";
  const prevMode = useRef(state.mode);

  const refresh = useCallback(async () => {
    const p = new URLSearchParams();
    if (q) p.set("q", q);
    if (scope === "doc") p.set("version_id", doc.version.id);
    if (tag) p.set("tag", tag);
    const [a, d] = await Promise.all([api.get("/api/notes?" + p), api.get("/api/notes?status=draft" + (scope === "doc" ? "&version_id=" + doc.version.id : ""))]);
    const seen = new Set(a.notes.map((n: any) => n.id));
    setNotes([...d.notes.filter((n: any) => !seen.has(n.id)), ...a.notes]);
    setAllTags(a.tags);
  }, [q, scope, tag, doc.version.id]);
  useEffect(() => { if (active) void refresh().catch(() => {}); }, [active, refresh]);

  // ---- draft persistence: nothing typed here should be lost to a crash or a closed tab
  const ensureDraft = useCallback(async (text: string, inputKind: "typed" | "dictation", audioRef: string | null = null): Promise<string> => {
    if (E.current.id) return E.current.id;
    if (!creating.current) {
      creating.current = (async () => {
        await ctx.modeSynced();
        const n = await api.post("/api/notes/drafts", { text, input_kind: inputKind, provenance: E.current.provenance, anchor: ctx.anchorInput(), audio_ref: audioRef });
        setEd((e) => ({ ...e, id: n.id }));
        E.current = { ...E.current, id: n.id };
        return n.id as string;
      })().finally(() => { creating.current = null; });
    }
    return creating.current;
  }, [ctx]);

  const onType = (text: string) => {
    setEd((e) => ({ ...e, text }));
    window.clearTimeout(saveTimer.current);
    if (E.current.existing) return;        // edits to a saved note are only stored on Save (as a revision)
    saveTimer.current = window.setTimeout(async () => {
      try {
        if (!text.trim() && !E.current.id) return;
        const id = await ensureDraft(text, "typed");
        await api.put(`/api/notes/${id}/draft`, { text: E.current.text });
      } catch (e) { say("Draft not saved yet: " + (e as Error).message); }
    }, 900);
  };

  // ---- dictation
  useEffect(() => {
    if (state.mode !== "note_recording") return;
    setLive("");
    const iv = window.setInterval(async () => {
      const snap = mic.snapshot();
      if (!snap) return;
      try { const r = await api.upload("/api/dictation/transcribe", snap); setLive(r.text); } catch { /* shown on stop */ }
    }, 4000);
    return () => window.clearInterval(iv);
  }, [state.mode]);

  useEffect(() => {
    const was = prevMode.current;
    prevMode.current = state.mode;
    if (was === "note_recording" && state.mode === "note_review") {
      void (async () => {
        const blob = await ctx.micStopped();
        if (!blob) { say("No audio was captured. You can type the note instead."); return; }
        try {
          await ctx.modeSynced();
          const r = await api.upload("/api/dictation/transcribe" + (retain ? "?retain_audio=true" : ""), blob);
          setEd((e) => ({ ...e, text: r.text, original: r.text, inputKind: "dictation", audioRef: r.audio_ref }));
          E.current = { ...E.current, text: r.text, original: r.text, inputKind: "dictation" };
          if (r.text.trim()) await ensureDraft(r.text, "dictation", r.audio_ref);    // raw transcript stored before any correction
        } catch (e) { say("Transcription failed: " + (e as Error).message + " Type the note instead."); }
      })();
    }
    if (!inNote && (was === "note_recording" || was === "note_review")) { setEd(blank()); setLive(""); void refresh().catch(() => {}); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.mode]);

  const start = (dictate: boolean) => { setEd(blank()); dispatch({ type: "NOTE_START", anchor: ctx.captureAnchor(), dictate }); };

  async function save(to: "paused" | "sandbox" | "resume") {
    window.clearTimeout(saveTimer.current);
    const e = E.current;
    if (!e.text.trim()) { say("The note is empty."); return; }
    try {
      const id = e.existing ? e.id! : await ensureDraft(e.original ?? e.text, e.inputKind, e.audioRef);
      await api.post(`/api/notes/${id}/confirm`, { text: e.text, provenance: e.provenance, quotation: e.quotation || null,
        tags: e.tags.split(",").map((t) => t.trim()).filter(Boolean) });
      say("Note saved.");
      finish(to);
    } catch (er) { say("Not saved: " + (er as Error).message + " Your draft is kept."); }
  }

  function finish(to: "paused" | "sandbox" | "resume") {
    dispatch({ type: "NOTE_DONE", to: to === "sandbox" ? "sandbox" : "paused" });
    if (to === "resume") ctx.resume();
  }

  async function discard() {
    window.clearTimeout(saveTimer.current);
    const id = E.current.id;
    if (id && !E.current.existing) {
      if (!window.confirm("Discard this draft? It can still be restored from deleted notes until you purge it.")) return;
      await api.del(`/api/notes/${id}`).catch(() => {});
    }
    finish(state.noteFrom);
  }

  async function edit(n: any) {
    if (inNote) return;
    dispatch({ type: "NOTE_START", anchor: ctx.captureAnchor(), dictate: false });
    setEd({ id: n.id, text: n.text, original: n.original_text, inputKind: n.input_kind, provenance: n.provenance, quotation: n.quotation ?? "",
      tags: n.tags.join(", "), existing: n.status !== "draft", audioRef: null });
  }

  async function exportNotes(format: "markdown" | "json") {
    const body = await api.post<string | object>("/api/exports/notes", { note_ids: notes.filter((n) => n.status !== "draft").map((n) => n.id), format, include_ai_excerpts: withAi });
    download(`isre-notes.${format === "markdown" ? "md" : "json"}`, typeof body === "string" ? body : JSON.stringify(body, null, 1), format === "markdown" ? "text/markdown" : "application/json");
  }

  if (inNote) {
    return (
      <div className="pane-body notes editing" data-testid="note-editor">
        <p className="pane-label notes-label">✎ My Notes — your own words</p>
        {state.mode === "note_recording" ? (
          <>
            <p className="rec" role="status" data-testid="recording">● Recording your note — local dictation only. Narration and the assistant are silent.</p>
            <p className="live" aria-live="polite">{live || "Listening…"}</p>
            <label className="check"><input type="checkbox" checked={retain} onChange={(e) => setRetain(e.target.checked)} /> Keep the original voice recording with the note</label>
            <div className="row"><button className="primary" data-testid="stop-recording" onClick={() => dispatch({ type: "NOTE_RECORDING_STOP" })}>■ Stop and review</button></div>
          </>
        ) : (
          <>
            {ed.inputKind === "dictation" && ed.original != null && (
              <details open><summary>Original transcript (kept unchanged)</summary><p className="original" data-testid="original-transcript">{ed.original}</p>
                <p className="muted small">Speech recognition makes mistakes. Correct the text below; the original stays in the note’s history.</p></details>
            )}
            <textarea rows={8} value={ed.text} onChange={(e) => onType(e.target.value)} placeholder="Write your observation…" aria-label="Note text" data-testid="note-text" autoFocus />
            <label>Kind <select value={ed.provenance} onChange={(e) => setEd({ ...ed, provenance: e.target.value })} data-testid="provenance">
              {PROV.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
            <label>Quotation (optional, kept separate from your words)
              <textarea rows={2} value={ed.quotation} onChange={(e) => setEd({ ...ed, quotation: e.target.value })} aria-label="Quotation" /></label>
            {ctx.selection && <button onClick={() => setEd({ ...ed, quotation: ctx.selection!.text })}>Use selected passage as quotation</button>}
            <label>Tags (comma-separated, yours) <input value={ed.tags} onChange={(e) => setEd({ ...ed, tags: e.target.value })} aria-label="Tags" /></label>
            <div className="row">
              <button className="primary" data-testid="save-note" onClick={() => save("paused")}>Save · stay paused</button>
              {state.sandboxOpen && <button data-testid="save-note-sandbox" onClick={() => save("sandbox")}>Save · back to sandbox</button>}
              <button data-testid="save-note-resume" onClick={() => save("resume")}>Save · resume reading</button>
            </div>
            <div className="row">
              <button onClick={() => finish(state.noteFrom)} data-testid="keep-draft">{ed.existing ? "Close without changes" : "Keep as draft and close"}</button>
              {!ed.existing && <button onClick={discard}>Discard draft</button>}
            </div>
          </>
        )}
      </div>
    );
  }

  return (
    <div className="pane-body notes" data-testid="notes">
      <p className="pane-label notes-label">✎ My Notes — your own words</p>
      <div className="row">
        <button className="primary" data-testid="type-note" onClick={() => start(false)}>✎ Type a note</button>
        <button data-testid="dictate-note" disabled={!session.dictation.available} onClick={() => start(true)}
          title={session.dictation.available ? "Dictate; transcribed on this computer" : "Local speech recognition is not installed (see README). Typing works without it."}>🎙 Dictate a note</button>
      </div>
      {!session.dictation.available && <p className="muted small">Dictation needs the optional local speech engine. Typed notes work now.</p>}
      {session.dictation.engine === "mock" && <p className="muted small">Test-only mock transcription engine is active.</p>}
      <div className="row filters">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search notes" aria-label="Search notes" />
        <select value={scope} onChange={(e) => setScope(e.target.value as any)} aria-label="Scope"><option value="doc">This document</option><option value="all">All notes</option></select>
        <select value={tag} onChange={(e) => setTag(e.target.value)} aria-label="Tag"><option value="">Any tag</option>{allTags.map((t) => <option key={t}>{t}</option>)}</select>
      </div>
      <ul className="note-list">
        {notes.map((n) => (
          <li key={n.id} className={"note prov-" + n.provenance} data-testid="note-item">
            <div className="note-meta"><span className="tag">{n.status === "draft" ? "Draft — not yet confirmed" : n.provenance_label}</span>
              <span className="muted small"> {new Date(n.created_at).toLocaleString()}{n.status === "revised" ? " · revised" : ""}{n.input_kind === "dictation" ? " · dictated" : ""}</span></div>
            <p className="note-text">{n.text}</p>
            {n.quotation && <blockquote>{n.quotation}</blockquote>}
            {n.tags.length > 0 && <p className="muted small">Tags: {n.tags.join(", ")}</p>}
            <div className="row small">
              {n.anchor && (n.anchor.version_id === doc.version.id
                ? <button className="link" disabled={n.anchor.tok_start == null} onClick={() => ctx.openPassage(n.anchor)}>Open passage · p. {n.anchor.page_label ?? "?"}</button>
                : <span className="muted">{n.anchor.cite_title}, p. {n.anchor.page_label}</span>)}
              <button className="link" onClick={() => edit(n)}>{n.status === "draft" ? "Resume draft" : "Edit"}</button>
              <button className="link" onClick={async () => setHistory(await api.get(`/api/notes/${n.id}`))}>History</button>
              <button className="link" onClick={async () => { if (window.confirm("Delete this note? It stays recoverable until you purge it.")) { await api.del(`/api/notes/${n.id}`); void refresh(); } }}>Delete</button>
            </div>
          </li>))}
        {!notes.length && <li className="muted">No notes yet for this selection.</li>}
      </ul>
      <div className="row">
        <button onClick={() => exportNotes("markdown")} data-testid="export-md">Export Markdown</button>
        <button onClick={() => exportNotes("json")}>Export JSON</button>
        <label className="check small"><input type="checkbox" checked={withAi} onChange={(e) => setWithAi(e.target.checked)} /> include excerpts I labelled as AI</label>
      </div>
      <p className="muted small">Exports contain only notes. Sandbox dialogue is never included.</p>
      {history && (
        <div className="dialog" role="dialog" aria-label="Note history">
          <h2>Note history</h2>
          <ol>{history.revisions.map((r: any) => <li key={r.id}><span className="tag">{r.change_type}</span> <span className="muted small">{new Date(r.created_at).toLocaleString()} · {r.editor}</span><p>{r.text}</p></li>)}</ol>
          <button onClick={() => setHistory(null)}>Close</button>
        </div>
      )}
    </div>
  );
}
