import { useCallback, useEffect, useState } from "react";
import { api, fmtTime, spokenMatch } from "./api";
import { waitJob } from "./Workspace";

/** Local library and import. Files are referenced where they are; nothing is copied or uploaded. */
export function Library({ session, onOpen }: { session: any; onOpen(docId: string, playTrackId?: string): void }) {
  const [docs, setDocs] = useState<any[]>([]);
  const [roots, setRoots] = useState<any[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [rootPath, setRootPath] = useState("");
  const [browse, setBrowse] = useState<any | null>(null);
  const [pick, setPick] = useState<{ purpose: "pdf" | "audio" | "transcript" | "relink"; docId?: string; bookOf?: string } | null>(null);
  const [edit, setEdit] = useState<any | null>(null);
  const [trackForm, setTrackForm] = useState<any | null>(null);
  const [job, setJob] = useState<any | null>(null);

  const refresh = useCallback(async () => {
    const [d, r] = await Promise.all([api.get("/api/documents"), api.get("/api/roots")]);
    setDocs(d.documents);
    setRoots(r.roots);
  }, []);
  useEffect(() => { void refresh().catch((e) => setMsg(e.message)); }, [refresh]);

  const run = async (label: string, fn: () => Promise<void>) => {
    setBusy(label); setMsg(null);
    try { await fn(); } catch (e) { setMsg((e as Error).message); } finally { setBusy(null); setJob(null); void refresh().catch(() => {}); }
  };
  const openBrowser = async (purpose: "pdf" | "audio" | "transcript" | "relink", docId?: string, bookOf?: string) => {
    if (!roots.length) { setMsg("Add an approved library folder first."); return; }
    setPick({ purpose, docId, bookOf });
    setBrowse({ ...(await api.get(`/api/browse?root_id=${roots[0].id}`)), root: roots[0] });
  };
  const go = async (root: any, rel: string) => setBrowse({ ...(await api.get(`/api/browse?root_id=${root.id}&rel=${encodeURIComponent(rel)}`)), root });

  const choose = (f: any) => {
    const p = pick!;
    setPick(null); setBrowse(null);
    if (p.purpose === "pdf") void run("Registering (hashing the file)…", async () => {
      const r = await api.post("/api/documents/register", { path: f.path });
      if (r.duplicate) setMsg("This exact file is already in the library; the new location was added as an alias.");
      if (r.encrypted) setMsg("This PDF is encrypted. Open its card and enter the password to extract text.");
      if (r.job_id) await waitJob(r.job_id, setJob);
      if (p.bookOf) {                                   // the next chapter of a book that comes as several PDFs
        const b = await api.post(`/api/documents/${p.bookOf}/book`, { document_id: r.document_id });
        setMsg(`Added as part ${b.parts.length} of “${b.book_title}”. Now add its narration with “Add narration” on the new part.`);
      } else setEdit(await api.get(`/api/documents/${r.document_id}`));
    });
    else if (p.purpose === "relink") void run("Checking file…", async () => { await api.post(`/api/documents/${p.docId}/relink`, { path: f.path }); setMsg("Relinked."); });
    else if (p.purpose === "audio") setTrackForm((t: any) => ({ ...t, path: f.path, name: f.name }));
    else setTrackForm((t: any) => ({ ...t, transcript_path: f.path, transcript_name: f.name }));
  };

  const kindWanted = pick?.purpose === "relink" ? "pdf" : pick?.purpose;

  // entries that share a book title are shown together, in book order, where the first of them stands in the list
  const groups: { book: string | null; docs: any[] }[] = [];
  for (const d of docs) {
    const g = d.book_title ? groups.find((x) => x.book === d.book_title) : undefined;
    if (g) g.docs.push(d); else groups.push({ book: d.book_title ?? null, docs: [d] });
  }
  for (const g of groups) g.docs.sort((x, y) => (x.book_seq ?? 0) - (y.book_seq ?? 0));

  const card = (d: any, part?: { n: number; of: number }) => {
            const recent = d.tracks.filter((t: any) => t.progress).sort((a: any, b: any) => (b.progress.updated_at > a.progress.updated_at ? 1 : -1))[0];
            const ex = d.extraction;
            return (
              <li key={d.id} className="doc" data-testid="doc-card">
                <div className="doc-head">
                  <div>{part && <span className="tag">Part {part.n} of {part.of}</span>} <strong>{d.title}</strong>{d.authors ? ` — ${d.authors}` : ""}{d.year ? ` (${d.year})` : ""}
                    {d.metadata_status !== "confirmed" && <span className="tag warn"> metadata unconfirmed</span>}
                    {d.version.file_status !== "ok" && <span className="tag warn"> source {d.version.file_status}</span>}</div>
                  <button className="primary" data-testid="open-doc" onClick={() => onOpen(d.id)}>{recent ? `Continue reading · ${fmtTime(recent.progress.time_ms)}` : "Open"}</button>
                </div>
                <p className="muted small">{d.version.page_count ?? "?"} pages · {ex ? `text ${ex.status}` + (Object.keys(ex.page_status_counts).length ? ` (${Object.entries(ex.page_status_counts).map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`).join(", ")})` : "") : d.version.encrypted ? "encrypted — password needed" : "text not extracted"}
                  {" · "}{d.version.paths[0]}</p>
                <ul className="tracks">{d.tracks.map((t: any) => {
                  // where this recording was stopped, unless it was played to the end
                  const resume: number | null = t.progress && !(t.duration_ms && t.progress.time_ms > t.duration_ms - 2000) ? t.progress.time_ms : null;
                  return (
                  <li key={t.id}><button className="play-track" data-testid="play-track" onClick={() => onOpen(d.id, t.id)}
                      aria-label={`Play ${t.chapter_label}` + (resume != null ? ` from ${fmtTime(resume)}` : "")}
                      title={resume != null ? "Opens the PDF and plays this recording from where you stopped" : "Opens the PDF and plays this recording from its start"}>
                      ▶ {resume != null ? `Play · ${fmtTime(resume)}` : "Play"}</button>{" "}
                    {t.chapter_label} <span className="muted small">({t.filename}, {t.duration_ms ? fmtTime(t.duration_ms) : "?"}{t.page_start != null ? `, PDF pages ${t.page_start + 1}–${t.page_end + 1}` : ""})</span>{" "}
                    {t.alignment ? <span className="tag" title={`The narration's words found on the pages. This track covers ${(t.alignment.stats.coverage * 100).toFixed(0)}% of the PDF's text.`}>matched {spokenMatch(t.alignment.stats)} · {t.alignment.stats.skipped_text_gaps + t.alignment.stats.audio_only_gaps} gap(s)</span>
                      : <span className="tag warn">not aligned</span>}{" "}
                    <button className="link" onClick={() => run("Aligning narration…", async () => {
                      const r = await api.post(`/api/tracks/${t.id}/align`, {});
                      if (r.job_id) await waitJob(r.job_id, setJob);
                    })}>{t.alignment ? "Re-align" : "Align"}</button>{" "}
                    <button className="link danger" data-testid="remove-track" onClick={() => {
                      if (window.confirm(`Remove the narration “${t.chapter_label}” from this entry?\n\nThe audio file stays on your disk. Only its link to this PDF and your place in it are forgotten.`))
                        void run("Removing narration…", async () => { await api.del(`/api/tracks/${t.id}`); setMsg("Narration removed. The audio file was not touched."); });
                    }}>Remove</button></li>); })}</ul>
                <div className="row small">
                  <button className="link" onClick={() => setEdit(d)}>Edit details</button>
                  <button className="link" data-testid="add-part" title="For a book that comes as one PDF per chapter. The new PDF keeps its own pages and narration and is listed under the same book."
                    onClick={() => openBrowser("pdf", undefined, d.id)}>Add another PDF to this book</button>
                  {part && part.n > 1 && <button className="link" onClick={() => run("Reordering…", async () => { await api.post(`/api/documents/${d.id}/book/move`, { earlier: true }); })}>Move earlier</button>}
                  {part && <button className="link" onClick={() => run("Updating…", async () => { await api.del(`/api/documents/${d.id}/book`); })}>Remove from book</button>}
                  <button className="link" onClick={() => setTrackForm({ docId: d.id, pages: d.version.page_count, chapter_label: "", page_from: "", page_to: "" })}>Add narration</button>
                  {d.version.file_status !== "ok" && <button className="link" onClick={() => openBrowser("relink", d.id)}>Relink file…</button>}
                  {(!ex || ex.status !== "done") && <button className="link" onClick={() => run("Extracting text…", async () => {
                    const password = d.version.encrypted ? window.prompt("PDF password (used once, not stored)") ?? undefined : undefined;
                    const r = await api.post(`/api/documents/${d.id}/extract`, { password });
                    await waitJob(r.job_id, setJob);
                  })}>Extract text</button>}
                  <button className="link danger" data-testid="remove-doc" onClick={() => {
                    if (window.confirm(`Remove “${d.title}” from the library?\n\nThe PDF and audio files stay on your disk, and your notes are kept. The page text, narration matching and reading position are forgotten; you can add the PDF again later.`))
                      void run("Removing…", async () => {
                        const r = await api.del(`/api/documents/${d.id}`);
                        setMsg(`Removed from the library. No file was deleted.${r.notes_kept ? ` ${r.notes_kept} note(s) made on it are kept.` : ""}`);
                      });
                  }}>Remove from library</button>
                  {ex?.status === "done" && ex.page_status_counts.needs_review > 0 && session?.ocr?.available && <button className="link" data-testid="read-scans" title="Reads pages that are pictures of text, using the Tesseract program on this computer. Narration is matched again afterwards."
                    onClick={() => run("Reading scanned pages…", async () => {
                      const r = await api.post(`/api/documents/${d.id}/extract`, {});
                      await waitJob(r.job_id, setJob);
                      for (const t of d.tracks) { const a = await api.post(`/api/tracks/${t.id}/align`, {}); if (a.job_id) await waitJob(a.job_id, setJob); }
                    })}>Read scanned pages</button>}
                </div>
              </li>);
          };


  return (
    <div className="library" data-testid="library">
      <header className="topbar"><strong>ISRE</strong><span className="muted"> · Interactive Scholarly Reading Environment</span><span className="spacer" />
        <span className="chip">Local only · AI: {session.provider.configured ? session.provider.name : "off"}</span></header>
      <div className="lib-body">
        {msg && <div className="banner" role="status">{msg} <button className="link" onClick={() => setMsg(null)}>Dismiss</button></div>}
        {busy && <div className="banner" role="status" data-testid="busy">{busy} {job && job.total ? `${job.progress}/${job.total} ${job.message ?? ""}` : ""}
          {job && <button onClick={() => api.post(`/api/jobs/${job.id}/cancel`)}>Cancel</button>}</div>}

        <h1>Library</h1>
        {!docs.length && <p>No documents yet. Add a PDF below{session.demo_available ? ", or try the synthetic sample." : "."}</p>}
        <ul className="doc-list">
          {groups.map((g) => g.book
            ? <li key={"book:" + g.book} className="book" data-testid="book-card">
                <div className="doc-head"><div><strong>{g.book}</strong> <span className="muted small">· {g.docs.length} PDFs, read in this order</span></div></div>
                <ul className="doc-list">{g.docs.map((d: any, i: number) => card(d, { n: i + 1, of: g.docs.length }))}</ul>
              </li>
            : card(g.docs[0]))}
        </ul>

        <h2>Add a document</h2>
        <div className="row">
          <button onClick={() => openBrowser("pdf")} data-testid="add-pdf">Choose a PDF from an approved folder…</button>
          {session.demo_available && <button data-testid="load-demo" onClick={() => run("Loading synthetic sample…", async () => { const r = await api.post("/api/demo/load"); onOpen(r.document_id); })}>
            Load the synthetic sample (not a real publication)</button>}
        </div>
        <h2>Approved folders</h2>
        <p className="muted small">ISRE only reads files inside folders you approve here. Originals stay where they are and are never modified, copied or uploaded.</p>
        <ul>{roots.map((r) => <li key={r.id}><code>{r.path}</code> {!r.online && <span className="tag warn">offline</span>}</li>)}</ul>
        <form className="row" onSubmit={(e) => { e.preventDefault(); void run("Adding folder…", async () => { await api.post("/api/roots", { path: rootPath }); setRootPath(""); }); }}>
          <input value={rootPath} onChange={(e) => setRootPath(e.target.value)} placeholder="Folder path, e.g. D:\Research\PDFs" aria-label="Folder path" size={50} />
          <button type="submit" disabled={!rootPath.trim()}>Approve folder</button>
        </form>
        <h2>Backup</h2>
        <button onClick={() => run("Backing up…", async () => { const r = await api.post("/api/backup"); setMsg(`Backup written to ${r.path} (${r.counts.notes} notes). Originals are not copied.`); })}>Back up notes and library data now</button>
      </div>

      {browse && pick && (
        <div className="dialog" role="dialog" aria-label="Choose a file">
          <h2>Choose {kindWanted === "pdf" ? "a PDF" : kindWanted === "audio" ? "a narration file" : "a transcript"}</h2>
          <div className="row">{roots.map((r) => <button key={r.id} aria-pressed={browse.root.id === r.id} onClick={() => go(r, "")}>{r.path}</button>)}</div>
          <p className="muted small">{browse.root.path}/{browse.rel}</p>
          <ul className="files">
            {browse.rel && <li><button className="link" onClick={() => go(browse.root, browse.rel.split("/").slice(0, -1).join("/"))}>↑ Up</button></li>}
            {browse.dirs.map((d: string) => <li key={d}><button className="link" onClick={() => go(browse.root, (browse.rel ? browse.rel + "/" : "") + d)}>📁 {d}</button></li>)}
            {browse.files.filter((f: any) => f.kind === kindWanted).map((f: any) => <li key={f.path}><button className="link" data-testid="file" onClick={() => choose(f)}>{f.name}</button> <span className="muted small">{(f.size / 1e6).toFixed(1)} MB</span></li>)}
          </ul>
          {pick.purpose === "audio" && trackForm && browse.files.some((f: any) => f.kind === "audio") && (
            <p><button className="primary" data-testid="add-folder" onClick={() => {
              const docId = trackForm.docId, root = browse.root, rel = browse.rel;
              setBrowse(null); setPick(null); setTrackForm(null);
              void run("Attaching every narration file in the folder…", async () => {
                const r = await api.post(`/api/documents/${docId}/tracks/folder`, { root_id: root.id, rel });
                const jobs = r.tracks.filter((t: any) => t.job_id);
                for (let i = 0; i < jobs.length; i++) { setBusy(`Aligning chapter ${i + 1} of ${jobs.length}…`); await waitJob(jobs[i].job_id, setJob); }
                setMsg(`${r.added} chapter(s) added.` + (r.without_timing ? ` ${r.without_timing} have no timing file, so they will play without highlighting.` : ""));
              });
            }}>Add all {browse.files.filter((f: any) => f.kind === "audio").length} audio files in this folder as chapters</button>
              <span className="muted small"> Timing files saved beside the audio are used automatically.</span></p>
          )}
          <button onClick={() => { setBrowse(null); setPick(null); }}>Cancel</button>
        </div>
      )}

      {edit && (
        <div className="dialog" role="dialog" aria-label="Document details">
          <h2>Confirm bibliographic details</h2>
          <p className="muted small">Values read from the PDF are unconfirmed until you save them. Leave unknown fields empty — nothing is invented.</p>
          <form onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); const body: any = { confirmed: true };
            f.forEach((v, k) => { body[k] = String(v).trim() || null; });
            void run("Saving…", async () => { await api.put(`/api/documents/${edit.id}/metadata`, body); setEdit(null); }); }}>
            {["title", "authors", "year", "edition", "publisher", "doi", "isbn"].map((k) => (
              <label key={k}>{k === "doi" || k === "isbn" ? k.toUpperCase() : k[0].toUpperCase() + k.slice(1)} <input name={k} defaultValue={edit[k] ?? ""} /></label>))}
            <label>Part of book <input name="book_title" defaultValue={edit.book_title ?? ""} placeholder="Leave empty if this PDF is the whole work" /></label>
            {edit.pages && <details><summary>Page labels ({edit.pages.length} pages)</summary>
              <p className="small">{edit.pages.map((p: any) => `PDF ${p.page_index + 1} → ${p.printed_label ? "“" + p.printed_label + "” (detected, unconfirmed)" : "no label"} [${p.status.replace(/_/g, " ")}]`).join(" · ")}</p></details>}
            <div className="row"><button className="primary" type="submit">Confirm and save</button><button type="button" onClick={() => setEdit(null)}>Later</button></div>
          </form>
        </div>
      )}

      {trackForm && !pick && (
        <div className="dialog" role="dialog" aria-label="Add narration">
          <h2>Add narration</h2>
          <p><button onClick={() => openBrowser("audio")}>Choose audio…</button> {trackForm.name ?? <span className="muted">MP3, M4A/M4B or WAV</span>}</p>
          <p><button onClick={() => openBrowser("transcript")}>Choose timed transcript (optional)…</button> {trackForm.transcript_name ?? <span className="muted">A timing file saved beside the audio is found automatically. Without one, local speech recognition is needed for highlighting.</span>}</p>
          <label>Chapter label <input value={trackForm.chapter_label} onChange={(e) => setTrackForm({ ...trackForm, chapter_label: e.target.value })} /></label>
          <div className="row"><label>From PDF page <input type="number" min={1} max={trackForm.pages} value={trackForm.page_from} onChange={(e) => setTrackForm({ ...trackForm, page_from: e.target.value })} /></label>
            <label>to PDF page <input type="number" min={1} max={trackForm.pages} value={trackForm.page_to} onChange={(e) => setTrackForm({ ...trackForm, page_to: e.target.value })} /></label></div>
          <p className="muted small">Use physical PDF page numbers (1–{trackForm.pages}). Leave empty to match against the whole document.</p>
          <div className="row">
            <button className="primary" disabled={!trackForm.path} onClick={() => { const t = trackForm; setTrackForm(null); void run("Attaching and aligning…", async () => {
              const r = await api.post(`/api/documents/${t.docId}/tracks`, { path: t.path, transcript_path: t.transcript_path ?? null, chapter_label: t.chapter_label || null,
                page_start: t.page_from ? Number(t.page_from) - 1 : null, page_end: t.page_to ? Number(t.page_to) - 1 : null });
              const a = await api.post(`/api/tracks/${r.track_id}/align`, {});
              if (a.job_id) await waitJob(a.job_id, setJob);
            }); }}>Attach and align</button>
            <button onClick={() => setTrackForm(null)}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}
