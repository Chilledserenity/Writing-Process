import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, fmtTime, spokenMatch, type Cue, type Gap, type Selection } from "./api";
import { cueAt, initialState, lastCueBefore, MODE_LABEL, reduce, type Effect, type Event, type ReturnAnchor, type State } from "./controller";
import { mic } from "./mic";
import { NotesPane } from "./NotesPane";
import { PdfView, type Flash, type PdfHandle } from "./PdfView";
import { SandboxPane } from "./SandboxPane";
import { DEFAULT_KEYS, loadKeys, ShortcutsDialog, type KeyMap } from "./shortcuts";

export interface Ctx {
  doc: any; track: any | null; state: State; dispatch(e: Event): void; session: any;
  selection: Selection | null; anchorInput(): any; captureAnchor(): ReturnAnchor;
  modeSynced(): Promise<void>; micStopped(): Promise<Blob | null>; openPassage(p: { page_index: number; tok_start: number; tok_end: number }): void;
  resume(replay?: boolean): void; currentMs(): number;
}

const RATES = [0.75, 1, 1.25, 1.5, 1.75, 2];
const LOCK_HINT = "Track and position are locked while the sandbox or a note holds your place. Resume reading, or end the session, to change them.";

export function Workspace({ docId, session, onHome, onOpen, playTrackId }: { docId: string; session: any; onHome(): void; onOpen?(docId: string): void; playTrackId?: string | null }) {
  const autoPlay = useRef<string | null>(playTrackId ?? null);      // set by a recording's Play button in the library; used once
  const [doc, setDoc] = useState<any>(null);
  const [trackId, setTrackId] = useState<string | null>(null);
  const [align, setAlign] = useState<{ alignment: any; cues: Cue[]; gaps: Gap[]; message?: string } | null>(null);
  const [state, setState] = useState<State>(initialState);
  const [timeMs, setTimeMs] = useState(0);
  const [durationMs, setDurationMs] = useState(0);
  const [activeCue, setActiveCue] = useState<Cue | null>(null);
  const [rate, setRate] = useState(1);
  const [volume, setVolume] = useState(() => Number(localStorage.getItem("isre.vol.narration") ?? 1));
  const [follow, setFollow] = useState(true);
  const [suspended, setSuspended] = useState(false);
  const [scale, setScale] = useState<number | "fit">("fit");
  const [page, setPage] = useState(0);
  const [numPages, setNumPages] = useState(0);
  const [pane, setPane] = useState<"sandbox" | "notes" | null>(null);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [flash, setFlash] = useState<Flash | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [sourceProblem, setSourceProblem] = useState<{ message: string; code?: string } | null>(null);
  const [sbSession, setSbSession] = useState<any>(null);
  const [showReport, setShowReport] = useState(false);
  const [showKeys, setShowKeys] = useState(false);
  const [keys, setKeys] = useState<KeyMap>(loadKeys);
  const [search, setSearch] = useState<{ q: string; res: any | null }>({ q: "", res: null });
  const [replayOnResume, setReplayOnResume] = useState(false);

  const audio = useRef<HTMLAudioElement>(null);
  const pdf = useRef<PdfHandle>(null);
  const S = useRef(state);
  const R = useRef({ align, rate, follow, trackId, doc, sbSession, selection, replayOnResume });
  R.current = { align, rate, follow, trackId, doc, sbSession, selection, replayOnResume };
  const modeChain = useRef<Promise<void>>(Promise.resolve());
  const micStop = useRef<Promise<Blob | null>>(Promise.resolve(null));
  const aiAbort = useRef<AbortController | null>(null);
  const restoreTo = useRef<number | null>(null);

  const track = useMemo(() => doc?.tracks.find((t: any) => t.id === trackId) ?? null, [doc, trackId]);
  const say = (m: string) => { setToast(m); window.setTimeout(() => setToast((t) => (t === m ? null : t)), 6000); };

  // ------------------------------------------------------------ progress checkpoint
  const checkpoint = useCallback((keepalive = false) => {
    const a = audio.current, tid = R.current.trackId;
    if (!a || !tid || !Number.isFinite(a.currentTime) || a.readyState === 0) return;
    void api.put(`/api/progress/${tid}`, { time_ms: Math.round(a.currentTime * 1000), playback_rate: R.current.rate,
      follow: R.current.follow, client_seq: Date.now() }, keepalive).catch(() => {});
  }, []);

  // ------------------------------------------------------------ controller
  const exec = useCallback((fx: Effect, prev: State) => {
    const a = audio.current;
    switch (fx) {
      case "PAUSE_NARRATION": a?.pause(); break;
      case "PLAY_NARRATION":
        a?.play().catch(() => { say("Playback could not start."); dispatch({ type: "PAUSE" }); });
        break;
      case "SEEK_TO_ANCHOR": if (a && prev.returnAnchor) a.currentTime = prev.returnAnchor.timeMs / 1000; break;
      case "REPLAY_LAST_SENTENCE": {
        const c = a && lastCueBefore(R.current.align?.cues ?? [], Math.round(a.currentTime * 1000));
        if (a && c) a.currentTime = c.start_ms / 1000;
        break;
      }
      case "STOP_ASSISTANT_AUDIO": window.speechSynthesis?.cancel(); break;
      case "CANCEL_AI_REQUESTS":
        aiAbort.current?.abort();
        if (R.current.sbSession) void api.post(`/api/sandbox/${R.current.sbSession.session_id}/cancel`).catch(() => {});
        break;
      case "STOP_MIC": micStop.current = mic.stop(); break;
      case "START_MIC_SANDBOX": case "START_MIC_NOTE": {
        const who = fx === "START_MIC_SANDBOX" ? "sandbox" : "note";
        void micStop.current.then(() => mic.start(who)).catch((e) => {
          say("Microphone unavailable: " + (e?.message ?? e) + " You can type instead.");
          dispatch(who === "sandbox" ? { type: "CANCEL" } : { type: "NOTE_RECORDING_STOP" });
        });
        break;
      }
      case "CHECKPOINT": checkpoint(); break;
      case "END_SANDBOX_SESSION": {
        const s = R.current.sbSession;
        if (s) void api.del(`/api/sandbox/${s.session_id}`).catch(() => {});
        setSbSession(null);
        break;
      }
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [checkpoint]);

  const dispatch = useCallback((e: Event) => {
    const prev = S.current;
    const r = reduce(prev, e);
    S.current = r.state;
    setState(r.state);
    for (const fx of r.effects) exec(fx, prev);
    if (r.state.mode !== prev.mode) {
      const mode = r.state.mode;
      modeChain.current = modeChain.current.then(() => api.put("/api/mode", { mode }).then(() => {}, () => {}));
    }
  }, [exec]);

  const captureAnchor = useCallback((): ReturnAnchor => {
    const a = audio.current!;
    if (S.current.mode === "reading") a.pause();          // stop the clock first, then read it
    return { trackId: R.current.trackId ?? "", timeMs: Math.round((a?.currentTime ?? 0) * 1000), capturedAt: Date.now() };
  }, []);

  const anchorInput = useCallback(() => {
    const ra = S.current.returnAnchor;
    const sel = R.current.selection;
    return { version_id: R.current.doc.version.id, track_id: R.current.trackId,
      time_ms: ra ? ra.timeMs : Math.round((audio.current?.currentTime ?? 0) * 1000),
      selection: sel ? { tok_start: sel.tok_start, tok_end: sel.tok_end } : null };
  }, []);

  // ------------------------------------------------------------ load document / track
  const loadDoc = useCallback(async () => {
    const d = await api.get(`/api/documents/${docId}`);
    setDoc(d);
    return d;
  }, [docId]);

  useEffect(() => {
    let dead = false;
    dispatch({ type: "PREPARING" });
    loadDoc().then((d) => {
      if (dead) return;
      const recent = [...d.tracks].filter((t: any) => t.progress).sort((x: any, y: any) => (y.progress.updated_at > x.progress.updated_at ? 1 : -1))[0];
      const asked = d.tracks.find((t: any) => t.id === autoPlay.current);
      if (!asked) autoPlay.current = null;
      setTrackId((asked ?? recent ?? d.tracks[0])?.id ?? null);
      dispatch({ type: "LOADED" });
    }).catch((e) => dispatch({ type: "FAIL", message: e.message }));
    return () => { dead = true; };
  }, [docId, loadDoc, dispatch]);

  useEffect(() => {
    if (!trackId) { setAlign(null); return; }
    let dead = false;
    setActiveCue(null);
    setAlign(null);
    api.get(`/api/tracks/${trackId}/cues`).then((c) => { if (!dead) setAlign(c); }).catch(() => {});
    api.get(`/api/progress/${trackId}`).then(({ progress }) => {
      if (dead) return;
      restoreTo.current = progress ? progress.time_ms : 0;
      if (progress) { setRate(progress.playback_rate); setFollow(!!progress.follow); }
      const a = audio.current;
      if (a && a.readyState >= 1) applyRestore();
    }).catch(() => {});
    return () => { dead = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [trackId]);

  // After reopening, bring the page that holds the saved position into view (once), without playing.
  const showRestored = useRef(false);
  useEffect(() => {
    if (!showRestored.current || !align || !numPages) return;
    const c = cueAt(align.cues, timeMs) ?? lastCueBefore(align.cues, timeMs);
    showRestored.current = false;
    if (c?.page_index != null) pdf.current?.scrollToPage(c.page_index);
  }, [align, numPages, timeMs]);

  function applyRestore() {
    const a = audio.current;
    if (!a || restoreTo.current == null) return;
    a.currentTime = restoreTo.current / 1000;      // restored PAUSED: nothing here calls play()
    restoreTo.current = null;
    showRestored.current = true;
    syncClock();
    if (autoPlay.current && autoPlay.current === R.current.trackId) {
      if (a.duration && a.currentTime > a.duration - 2) a.currentTime = 0;      // finished last time: start again
      dispatch({ type: "PLAY" });
    }
    autoPlay.current = null;
  }

  // ------------------------------------------------------------ the media clock is the only clock
  const syncClock = useCallback(() => {
    const a = audio.current;
    if (!a) return;
    const ms = Math.round(a.currentTime * 1000);
    setTimeMs(ms);
    const c = cueAt(R.current.align?.cues ?? [], ms);
    setActiveCue((cur) => (cur?.seq === c?.seq && cur?.start_ms === c?.start_ms ? cur : c));
  }, []);

  useEffect(() => {
    if (state.mode !== "reading") return;
    let raf = 0;
    const tick = () => { syncClock(); raf = requestAnimationFrame(tick); };
    raf = requestAnimationFrame(tick);
    const iv = window.setInterval(() => checkpoint(), 5000);
    return () => { cancelAnimationFrame(raf); window.clearInterval(iv); };
  }, [state.mode, syncClock, checkpoint]);

  useEffect(() => { syncClock(); }, [align, syncClock]);
  useEffect(() => { if (audio.current) audio.current.playbackRate = rate; }, [rate, trackId]);
  useEffect(() => { if (audio.current) audio.current.volume = volume; localStorage.setItem("isre.vol.narration", String(volume)); }, [volume, trackId]);
  useEffect(() => {
    const bye = () => checkpoint(true);
    window.addEventListener("pagehide", bye);
    return () => { window.removeEventListener("pagehide", bye); bye(); window.speechSynthesis?.cancel(); void mic.stop(); };
  }, [checkpoint]);

  // ------------------------------------------------------------ actions
  const ask = useCallback(async () => {
    if (S.current.mode !== "reading" && S.current.mode !== "paused") { setPane("sandbox"); return; }
    const anchor = captureAnchor();
    dispatch({ type: "ASK", anchor });
    setPane("sandbox");
    try {
      const s = await api.post("/api/sandbox/sessions", { ...anchorInput(), scope: "publication",
        cloud_acknowledged: session.provider.is_cloud ? window.confirm(session.provider.disclosure + "\n\nStart a cloud session?") : false });
      setSbSession(s);
    } catch (e) {
      say((e as Error).message);
    }
  }, [captureAnchor, dispatch, anchorInput, session]);

  const resume = useCallback((replay?: boolean) => {
    setSuspended(false);
    dispatch({ type: "RESUME", replaySentence: replay ?? R.current.replayOnResume });
  }, [dispatch]);

  const seek = (ms: number) => {
    const a = audio.current;
    if (!a) return;
    a.currentTime = Math.max(0, Math.min(ms, durationMs || ms)) / 1000;
    syncClock();
    checkpoint();
  };

  const seekToSelection = () => {
    if (!selection || !align) return;
    const c = align.cues.find((q) => q.sentence_seq === selection.sentence_seq) ??
      align.cues.find((q) => selection.tok_start >= q.tok_start && selection.tok_start <= q.tok_end);
    if (!c) { say("This passage is not aligned to the narration, so there is no time to seek to."); return; }
    if (S.current.mode !== "paused" && S.current.mode !== "reading") { say("Use Resume or end the current mode before seeking."); return; }
    seek(c.start_ms);
    setSuspended(false);
  };

  const setManualAnchor = async () => {
    if (!selection || !trackId) return;
    if (!window.confirm(`Pair the current narration time (${fmtTime(timeMs)}) with the selected passage? This adds a manual cue and re-runs alignment.`)) return;
    try {
      const r = await api.post(`/api/tracks/${trackId}/manual-anchors`, { sentence_seq: selection.sentence_seq, time_ms: timeMs });
      if (r.job_id) await waitJob(r.job_id);
      setAlign(await api.get(`/api/tracks/${trackId}/cues`));
      say("Manual cue added.");
    } catch (e) { say((e as Error).message); }
  };

  const openPassage = useCallback(async (p: { page_index: number; tok_start: number; tok_end: number }) => {
    const rects = (await pdf.current?.rectsFor(p.page_index, p.tok_start, p.tok_end)) ?? [];
    setSuspended(true);          // browsing never moves the frozen anchor
    setFlash({ page_index: p.page_index, rects, nonce: Date.now() });
  }, []);

  const ctx: Ctx = { doc, track, state, dispatch, session, selection, anchorInput, captureAnchor,
    modeSynced: () => modeChain.current, micStopped: () => micStop.current, openPassage, resume,
    currentMs: () => Math.round((audio.current?.currentTime ?? 0) * 1000) };

  // ------------------------------------------------------------ keyboard
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      const typing = t.tagName === "TEXTAREA" || t.tagName === "INPUT" || t.tagName === "SELECT" || t.isContentEditable;
      if (e.key === "Escape") { dispatch({ type: "CANCEL" }); setShowReport(false); setShowKeys(false); return; }
      if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
      const k = e.key === " " ? "Space" : e.key.length === 1 ? e.key.toLowerCase() : e.key;
      const act = (Object.keys(keys) as (keyof KeyMap)[]).find((a) => keys[a] === k);
      if (!act) return;
      e.preventDefault();
      if (act === "playPause") dispatch(S.current.mode === "reading" ? { type: "PAUSE" } : { type: "PLAY" });
      else if (act === "ask") void ask();
      else if (act === "note") { setPane("notes"); dispatch({ type: "NOTE_START", anchor: captureAnchor(), dictate: false }); }
      else if (act === "resume") resume();
      else if (act === "back") seek(timeMs - 10000);
      else if (act === "forward") seek(timeMs + 10000);
      else if (act === "follow") { setFollow((f) => !f); setSuspended(false); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // ------------------------------------------------------------ derived status
  const gapNow = align?.gaps.find((g) => g.kind === "audio_only" && timeMs >= g.start_ms && timeMs < g.end_ms);
  const last = align ? lastCueBefore(align.cues, timeMs) : null;
  const unaligned = !!align?.alignment && !activeCue && state.mode === "reading" && (gapNow || !last || timeMs - last.end_ms > 1500);
  const pageMeta = doc?.pages?.[page];
  const label = pageMeta?.printed_label ?? pageMeta?.pdf_label ?? null;
  const interrupted = state.mode !== "reading" && state.mode !== "paused" && state.mode !== "idle" && state.mode !== "preparing";

  if (!doc) return <div className="center" role="status">{state.error ?? "Opening…"}</div>;

  return (
    <div className={"workspace mode-" + state.mode} data-mode={state.mode} data-testid="workspace">
      <header className="topbar">
        <button className="ghost" onClick={() => { checkpoint(); onHome(); }} aria-label="Open library">☰ Library</button>
        <div className="title" title={doc.title}>
          <strong>{doc.title}</strong>
          <span className="muted"> {doc.authors ? "· " + doc.authors : ""}{doc.metadata_status !== "confirmed" ? " · metadata unconfirmed" : ""}</span>
        </div>
        {doc.book && <span className="chip" data-testid="book-nav" title={doc.book.title}>
          {doc.book.previous && <button className="link" aria-label={"Previous part: " + doc.book.previous.title} onClick={() => { checkpoint(); onOpen?.(doc.book.previous.id); }}>◂</button>}
          {" "}Part {doc.book.position}/{doc.book.parts.length}{" "}
          {doc.book.next && <button className="link" data-testid="next-part" aria-label={"Next part: " + doc.book.next.title} onClick={() => { checkpoint(); onOpen?.(doc.book.next.id); }}>▸</button>}
        </span>}
        <span className="chip" data-testid="page-label" title="Printed page label and physical PDF page">
          {label ? `p. ${label}` : "p. —"} <span className="muted">(PDF {page + 1}/{numPages || doc.version.page_count})</span>
        </span>
        <span className="chip" aria-label="Audio position">{fmtTime(timeMs)} / {fmtTime(durationMs)}</span>
        <span className={"chip mode"} role="status" aria-live="polite" data-testid="mode">
          {state.mode === "reading" ? "▶" : state.mode.startsWith("sandbox") ? "◇" : state.mode.startsWith("note") ? "✎" : "❚❚"} {MODE_LABEL[state.mode]}
        </span>
        <span className="chip" title={session.provider.description}>AI: {session.provider.configured ? (session.provider.is_cloud ? "cloud" : session.provider.name) : "off"}</span>
        <button className="ghost" onClick={() => setShowKeys(true)} aria-label="Keyboard shortcuts">⌨</button>
      </header>

      {sourceProblem && (
        <div className="banner warn" role="alert">
          <strong>Source file unavailable.</strong> {sourceProblem.message} Your notes and reading position are kept.
          <button onClick={onHome}>Relink in library</button>
        </div>
      )}
      {doc.extraction && Object.entries(doc.extraction.page_status_counts).some(([k]) => k === "needs_review" || k === "failed") && (
        <div className="banner" role="note">
          Some pages have no usable text ({Object.entries(doc.extraction.page_status_counts).filter(([k]) => k !== "native_ok").map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`).join(", ")}).
          They are shown but cannot be searched or aligned.
        </div>
      )}

      <main className="main">
        <section className="reader">
          <div className="reader-tools">
            <button onClick={() => setScale((s) => (s === "fit" ? 1 : Math.max(0.5, +(s - 0.15).toFixed(2))))} aria-label="Zoom out">−</button>
            <button onClick={() => setScale("fit")} aria-pressed={scale === "fit"}>Fit width</button>
            <button onClick={() => setScale((s) => (s === "fit" ? 1.25 : Math.min(3, +(s + 0.15).toFixed(2))))} aria-label="Zoom in">+</button>
            <form className="search" onSubmit={async (e) => { e.preventDefault(); if (search.q.trim()) setSearch({ q: search.q, res: await api.get(`/api/documents/${docId}/search?q=${encodeURIComponent(search.q)}`).catch((er) => ({ error: er.message })) }); }}>
              <input value={search.q} onChange={(e) => setSearch({ q: e.target.value, res: null })} placeholder="Search this document" aria-label="Search this document" />
              <button type="submit">Search</button>
            </form>
            {selection && (
              <span className="sel-tools" data-testid="selection-tools">
                <button onClick={seekToSelection}>Play from selection</button>
                {track && <button onClick={setManualAnchor} title="Pair the current narration time with this passage">Set narration position here</button>}
              </span>
            )}
          </div>
          {search.res && (
            <div className="search-results" role="region" aria-label="Search results">
              {search.res.error ? <p>{search.res.error}</p> : <>
                <p className="muted">{search.res.total} matching sentence(s), ranked. Selective lexical search of extracted text
                  {search.res.unsearchable_pages ? ` — ${search.res.unsearchable_pages} page(s) could not be searched` : ""}. <button className="link" onClick={() => setSearch({ q: "", res: null })}>Close</button></p>
                <ul>{search.res.results.map((r: any) => (
                  <li key={r.evidence_id}><button className="link" onClick={() => openPassage(r)}>p. {r.page_label}</button> {r.text}</li>))}</ul>
              </>}
            </div>
          )}
          <PdfView ref={pdf} docId={docId} scale={scale} activeCue={activeCue} follow={follow && !suspended && state.mode === "reading"} flash={flash}
            onUserScroll={() => { if (S.current.mode === "reading" && R.current.follow) setSuspended(true); }}
            onSelection={setSelection} onVisiblePage={setPage} onLoaded={(n) => { setNumPages(n); setSourceProblem(null); }}
            onError={(message, code) => setSourceProblem({ message, code })} />
          {(suspended || interrupted) && (activeCue || last) && (
            <button className="return" data-testid="return-to-narration" onClick={() => {
              const c = activeCue ?? last!;
              setFlash(null);
              if (c.page_index != null) pdf.current?.scrollToPage(c.page_index);
              setSuspended(false);
            }}>↩ Return to narration position</button>
          )}
        </section>

        {pane && (
          <aside className={"pane pane-" + pane} aria-label={pane === "sandbox" ? "AI sandbox" : "My notes"}>
            <div className="pane-tabs" role="tablist">
              <button role="tab" aria-selected={pane === "sandbox"} onClick={() => setPane("sandbox")}>◇ AI Sandbox</button>
              <button role="tab" aria-selected={pane === "notes"} onClick={() => setPane("notes")}>✎ My Notes</button>
              <button className="ghost" onClick={() => setPane(null)} aria-label="Collapse side pane">×</button>
            </div>
            <div hidden={pane !== "sandbox"}><SandboxPane ctx={ctx} sbSession={sbSession} onAsk={ask} say={say} aiAbort={aiAbort} /></div>
            <div hidden={pane !== "notes"}><NotesPane ctx={ctx} say={say} active={pane === "notes"} /></div>
          </aside>
        )}
      </main>

      <footer className="transport" aria-label="Narration controls">
        {doc.tracks.length ? (
          <>
            <select value={trackId ?? ""} aria-label="Chapter / track" disabled={interrupted} title={interrupted ? LOCK_HINT : undefined}
              onChange={(e) => { checkpoint(); dispatch({ type: "PAUSE" }); setTrackId(e.target.value); }}>
              {doc.tracks.map((t: any) => <option key={t.id} value={t.id}>{t.chapter_label}</option>)}
            </select>
            <button onClick={() => seek(timeMs - 10000)} aria-label="Back 10 seconds" disabled={interrupted}>⟲ 10</button>
            {state.mode === "reading"
              ? <button className="primary" data-testid="pause" onClick={() => dispatch({ type: "PAUSE" })}>❚❚ Pause</button>
              : interrupted
                ? <button className="primary" data-testid="resume" onClick={() => resume()}>▶ Resume reading{state.returnAnchor ? ` at ${fmtTime(state.returnAnchor.timeMs)}` : ""}</button>
                : <button className="primary" data-testid="play" onClick={() => dispatch({ type: "PLAY" })}>▶ Play</button>}
            <button onClick={() => seek(timeMs + 10000)} aria-label="Forward 10 seconds" disabled={interrupted}>10 ⟳</button>
            <input className="timeline" type="range" min={0} max={durationMs || 1} value={timeMs} aria-label="Timeline" disabled={interrupted}
              onChange={(e) => seek(Number(e.target.value))} />
            <select value={rate} onChange={(e) => { setRate(Number(e.target.value)); window.setTimeout(() => checkpoint(), 0); }} aria-label="Speed">
              {RATES.map((r) => <option key={r} value={r}>{r}×</option>)}
            </select>
            <label className="check">Vol <input type="range" min={0} max={1} step={0.05} value={volume} onChange={(e) => setVolume(Number(e.target.value))} aria-label="Narration volume" style={{ width: "5rem" }} /></label>
            <label className="check"><input type="checkbox" checked={follow} onChange={(e) => { setFollow(e.target.checked); setSuspended(false); }} /> Follow</label>
            <label className="check" title="Replay the last sentence when resuming (default: exact position)"><input type="checkbox" checked={replayOnResume} onChange={(e) => setReplayOnResume(e.target.checked)} /> Replay sentence</label>
            <button onClick={() => setShowReport(true)} data-testid="alignment-report">
              {align?.alignment ? `Matched ${spokenMatch(align.alignment.stats)}${align.gaps.length ? ` · ${align.gaps.length} gap(s)` : ""}` : "No alignment"}
            </button>
          </>
        ) : <span className="muted">No narration attached. Add a track from the library.</span>}
        <span className="spacer" />
        {interrupted && <span className="chip" role="status" data-testid="transport-locked">🔒 {LOCK_HINT}</span>}
        {unaligned && <span className="chip warn" role="status" data-testid="unaligned">Alignment unavailable here{gapNow ? " (narration not in text)" : ""} — audio continues{last?.page_label ? `, last known p. ${last.page_label}` : ""}</span>}
        {activeCue && activeCue.status !== "matched" && <span className="chip warn" role="status">≈ {activeCue.status} highlight</span>}
        <button data-testid="ask" onClick={() => void ask()} disabled={state.mode.startsWith("note")}>◇ Ask</button>
        <button data-testid="note" onClick={() => { setPane("notes"); if (!state.mode.startsWith("note")) dispatch({ type: "NOTE_START", anchor: captureAnchor(), dictate: false }); }}>✎ Note</button>
        <audio ref={audio} preload="metadata" src={trackId ? `/api/tracks/${trackId}/audio` : undefined} data-testid="audio"
          onLoadedMetadata={(e) => { setDurationMs(Math.round(e.currentTarget.duration * 1000)); e.currentTarget.playbackRate = rate; applyRestore(); }}
          onSeeked={syncClock} onRateChange={syncClock} onPause={syncClock} onTimeUpdate={syncClock}
          onEnded={() => {
            dispatch({ type: "ENDED" });
            const i = doc.tracks.findIndex((t: any) => t.id === trackId);
            if (i === doc.tracks.length - 1 && doc.book?.next) say(`End of this part. Next: “${doc.book.next.title}” — use ▸ beside the title.`);
          }}
          onError={() => { if (trackId) api.get(`/api/tracks/${trackId}/audio`).catch((e: ApiError) => say(e.message)); }} />
      </footer>

      {toast && <div className="toast" role="status" aria-live="polite">{toast}</div>}
      {showReport && align && <AlignmentReport data={align} onClose={() => setShowReport(false)} onSeek={(ms) => { if (!interrupted) seek(ms); }} />}
      {showKeys && <ShortcutsDialog keys={keys} onChange={setKeys} onClose={() => setShowKeys(false)} defaults={DEFAULT_KEYS} />}
    </div>
  );
}

export async function waitJob(id: string, onProgress?: (j: any) => void): Promise<any> {
  for (;;) {
    const j = await api.get(`/api/jobs/${id}`);
    onProgress?.(j);
    if (["done", "failed", "cancelled", "interrupted"].includes(j.status)) {
      if (j.status !== "done") throw new Error(j.error || j.message || `Job ${j.status}`);
      return j;
    }
    await new Promise((r) => setTimeout(r, 400));
  }
}

function AlignmentReport({ data, onClose, onSeek }: { data: { alignment: any; cues: Cue[]; gaps: Gap[]; message?: string }; onClose(): void; onSeek(ms: number): void }) {
  const a = data.alignment;
  if (!a) return <div className="dialog" role="dialog" aria-label="Alignment report"><p>{data.message}</p><button onClick={onClose}>Close</button></div>;
  const s = a.stats, n = data.cues.length;
  const samples = n ? [data.cues[0], data.cues[n >> 1], data.cues[n - 1]] : [];
  const unsure = data.cues.filter((c) => c.status !== "matched");
  return (
    <div className="dialog" role="dialog" aria-label="Alignment report" data-testid="report">
      <h2>Alignment report</h2>
      {s.spoken_units ? <p><strong>{(100 * s.spoken_units_matched / s.spoken_units).toFixed(1)}%</strong> of the spoken words were found on the pages ({s.spoken_units_matched}/{s.spoken_units}).</p> : null}
      <p><strong>{(s.coverage * 100).toFixed(1)}%</strong> of the text in range is covered by this narration ({s.matched_tokens}/{s.eligible_tokens}; low is normal for one chapter of a longer PDF) · {s.cues_matched} matched and {s.cues_uncertain} uncertain cue(s){s.manual_cues ? ` · ${s.manual_cues} manual` : ""} ·
        audio-only {fmtTime(s.audio_only_ms)} · engine {a.engine} ({s.timing_basis}-level timing)</p>
      <p className="muted">Coverage measures word matching, not timing accuracy. Excluded from narration (still searchable): {Object.entries(s.excluded_tokens_by_role).map(([k, v]) => `${v} ${k}`).join(", ") || "none"}.</p>
      <h3>Check these samples</h3>
      <ul>{samples.map((c, i) => <li key={i}><button className="link" onClick={() => onSeek(c.start_ms)}>{["Beginning", "Middle", "End"][i]} · {fmtTime(c.start_ms)}</button> p. {c.page_label}: {c.text.slice(0, 90)}</li>)}</ul>
      <h3>Unmatched and uncertain regions ({data.gaps.length + unsure.length})</h3>
      {!data.gaps.length && !unsure.length && <p>None.</p>}
      <ul data-testid="gap-list">
        {data.gaps.map((g) => <li key={"g" + g.seq}><span className="tag">{g.kind === "audio_only" ? "Spoken, not in text" : "In text, not narrated"}</span>{" "}
          <button className="link" onClick={() => onSeek(g.start_ms)}>{fmtTime(g.start_ms)}{g.kind === "audio_only" ? "–" + fmtTime(g.end_ms) : ""}</button> {g.text.slice(0, 140)}</li>)}
        {unsure.map((c) => <li key={"c" + c.seq}><span className="tag">Uncertain cue</span> <button className="link" onClick={() => onSeek(c.start_ms)}>{fmtTime(c.start_ms)}</button> {c.text.slice(0, 120)}</li>)}
      </ul>
      <p className="muted">To correct a passage: select it in the page, move the audio to where it is spoken, then choose “Set narration position here”.</p>
      <button onClick={onClose}>Close</button>
    </div>
  );
}
