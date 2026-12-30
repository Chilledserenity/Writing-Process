import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { api, type Cue, type Selection } from "./api";
import "./pdf-textlayer.css";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

type Tok = [seq: number, sentence: number, role: string, x0: number, y0: number, x1: number, y1: number];
export interface Flash { page_index: number; rects: number[][]; nonce: number }
export interface PdfHandle {
  scrollToPage(i: number): void;
  tokens(i: number): Promise<Tok[]>;
  rectsFor(page: number, tokStart: number, tokEnd: number): Promise<number[][]>;
}
interface Props {
  docId: string; scale: number | "fit"; activeCue: Cue | null; follow: boolean; flash: Flash | null;
  onUserScroll(): void; onSelection(s: Selection | null): void; onVisiblePage(i: number): void;
  onLoaded(numPages: number): void; onError(message: string, code?: string): void;
}
/** PDF user-space rectangle -> viewport pixels [xa, ya, xb, yb] (handles zoom, rotation and crop). */
function vrect(vp: pdfjs.PageViewport, rc: number[]): number[] {
  const [a, b] = vp.convertToViewportPoint(rc[0], rc[1]);
  const [c, d] = vp.convertToViewportPoint(rc[2], rc[3]);
  return [a, b, c, d];
}
interface Rendered { viewport: pdfjs.PageViewport; task: pdfjs.RenderTask | null; canvas: HTMLCanvasElement }

/**
 * Original-page PDF viewer. Pages render lazily (visible + nearby only) and canvases are
 * released when far off-screen. Highlights are transparent overlay boxes positioned through
 * the PDF.js viewport transform from PDF user-space rectangles; the PDF itself is never modified.
 * No annotation layer is created, so embedded links/scripts are inert.
 */
export const PdfView = forwardRef<PdfHandle, Props>(function PdfView(props, ref) {
  const host = useRef<HTMLDivElement>(null);
  const P = useRef(props);
  P.current = props;
  const st = useRef({
    pdf: null as pdfjs.PDFDocumentProxy | null, els: [] as HTMLDivElement[], rendered: new Map<number, Rendered>(),
    tokens: new Map<number, Promise<Tok[]>>(), scale: 1, programmatic: 0, observer: null as IntersectionObserver | null,
    gen: 0, lastCueSeq: -1,
  });

  const tokens = (i: number) => {
    const s = st.current;
    if (!s.tokens.has(i)) {
      s.tokens.set(i, api.get(`/api/documents/${P.current.docId}/pages/${i}/tokens`).then((r) => r.tokens as Tok[]).catch(() => []));
    }
    return s.tokens.get(i)!;
  };

  function drawHighlights(i: number) {
    const s = st.current, el = s.els[i], r = s.rendered.get(i);
    if (!el || !r) return;
    const layer = el.querySelector<HTMLDivElement>(".hl-layer")!;
    layer.replaceChildren();
    const add = (rects: number[][], cls: string, label: string) => {
      for (const rc of rects) {
        const [a, b, c, d] = vrect(r.viewport, rc);
        const div = document.createElement("div");
        div.className = "hl " + cls;
        div.dataset.testid = "highlight";
        div.title = label;
        div.style.left = Math.min(a, c) - 1 + "px";
        div.style.top = Math.min(b, d) - 1 + "px";
        div.style.width = Math.abs(a - c) + 2 + "px";
        div.style.height = Math.abs(b - d) + 2 + "px";
        layer.appendChild(div);
      }
    };
    const cue = P.current.activeCue;
    for (const g of cue?.rects ?? []) if (g.page_index === i) add(g.rects, "hl-" + cue!.status, cue!.status === "matched" ? "Narration position" : `Narration position (${cue!.status})`);
    const f = P.current.flash;
    if (f && f.page_index === i) add(f.rects, "hl-flash", "Source passage");
  }

  async function renderPage(i: number) {
    const s = st.current, gen = s.gen;
    if (!s.pdf || s.rendered.has(i)) return;
    const el = s.els[i];
    const page = await s.pdf.getPage(i + 1);
    if (gen !== s.gen || s.rendered.has(i)) return;
    const viewport = page.getViewport({ scale: s.scale });
    el.style.width = viewport.width + "px";
    el.style.height = viewport.height + "px";
    for (const v of ["--scale-factor", "--total-scale-factor"]) el.style.setProperty(v, String(s.scale));
    el.style.setProperty("--user-unit", "1");
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const canvas = document.createElement("canvas");
    canvas.width = Math.floor(viewport.width * dpr);
    canvas.height = Math.floor(viewport.height * dpr);
    canvas.style.width = viewport.width + "px";
    canvas.style.height = viewport.height + "px";
    canvas.setAttribute("aria-hidden", "true");
    const text = document.createElement("div");
    text.className = "textLayer";
    const hl = document.createElement("div");
    hl.className = "hl-layer";
    el.replaceChildren(canvas, hl, text);
    const task = page.render({ canvas, viewport, transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : undefined });
    s.rendered.set(i, { viewport, task, canvas });
    try {
      await task.promise;
      await new pdfjs.TextLayer({ textContentSource: page.streamTextContent(), container: text, viewport }).render();
    } catch (e) {
      if ((e as Error).name !== "RenderingCancelledException") console.warn("page render failed", i);
    }
    if (gen !== s.gen) return;
    el.dataset.rendered = "1";
    drawHighlights(i);
  }

  function releasePage(i: number) {
    const s = st.current, r = s.rendered.get(i);
    if (!r) return;
    r.task?.cancel();
    r.canvas.width = r.canvas.height = 0;     // frees the bitmap
    s.rendered.delete(i);
    const el = s.els[i];
    delete el.dataset.rendered;
    el.replaceChildren();
  }

  async function layout(resetScroll: boolean) {
    const s = st.current, h = host.current;
    if (!s.pdf || !h) return;
    s.gen++;
    const keep = currentPage();
    [...s.rendered.keys()].forEach(releasePage);
    const first = await s.pdf.getPage(1);
    const base = first.getViewport({ scale: 1 });
    s.scale = P.current.scale === "fit" ? Math.max(0.4, (h.clientWidth - 32) / base.width) : P.current.scale;
    const vp = first.getViewport({ scale: s.scale });
    for (const el of s.els) { el.style.width = vp.width + "px"; el.style.height = vp.height + "px"; }
    if (!resetScroll) { s.programmatic = performance.now() + 500; s.els[keep]?.scrollIntoView({ block: "start" }); }
    s.observer?.disconnect();
    s.observer = new IntersectionObserver((entries) => {
      for (const en of entries) {
        const i = Number((en.target as HTMLElement).dataset.page);
        if (en.isIntersecting) void renderPage(i);
        else if (Math.abs(i - currentPage()) > 3) releasePage(i);
      }
    }, { root: h, rootMargin: "900px 0px" });
    s.els.forEach((el) => s.observer!.observe(el));
  }

  function currentPage(): number {
    const h = host.current, s = st.current;
    if (!h) return 0;
    const mid = h.scrollTop + h.clientHeight / 2;
    for (let i = 0; i < s.els.length; i++) {
      const el = s.els[i];
      if (el.offsetTop + el.offsetHeight >= mid) return i;
    }
    return Math.max(0, s.els.length - 1);
  }

  // ---- load document
  useEffect(() => {
    const s = st.current, h = host.current!;
    let dead = false;
    const task = pdfjs.getDocument({
      url: `/api/documents/${props.docId}/pdf`, rangeChunkSize: 1 << 18, disableAutoFetch: true,
      enableXfa: false, standardFontDataUrl: "/pdfjs/standard_fonts/", cMapUrl: "/pdfjs/cmaps/",
      wasmUrl: "/pdfjs/wasm/", iccUrl: "/pdfjs/iccs/",
    });
    task.promise.then(async (pdf) => {
      if (dead) return;
      s.pdf = pdf;
      h.replaceChildren();
      s.els = [];
      for (let i = 0; i < pdf.numPages; i++) {
        const el = document.createElement("div");
        el.className = "pdf-page";
        el.dataset.page = String(i);
        el.setAttribute("role", "img");
        el.setAttribute("aria-label", `PDF page ${i + 1}`);
        h.appendChild(el);
        s.els.push(el);
      }
      await layout(true);
      P.current.onLoaded(pdf.numPages);
    }).catch(async (e) => {
      if (dead) return;
      // surface the backend's structured reason (missing / changed source) rather than a parser error
      try { await api.get(`/api/documents/${props.docId}/pdf`); P.current.onError(String(e?.message ?? e)); }
      catch (ae: any) { P.current.onError(ae.message, ae.code); }
    });
    return () => {
      dead = true;
      s.gen++;
      s.observer?.disconnect();
      [...s.rendered.keys()].forEach(releasePage);
      s.tokens.clear();
      void task.destroy();
      s.pdf = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.docId]);

  useEffect(() => { void layout(false); /* eslint-disable-next-line */ }, [props.scale]);
  useEffect(() => {
    const h = host.current!;
    const ro = new ResizeObserver(() => { if (P.current.scale === "fit") void layout(false); });
    ro.observe(h);
    return () => ro.disconnect();
    // eslint-disable-next-line
  }, []);

  // ---- highlights + follow
  useEffect(() => {
    const s = st.current;
    s.rendered.forEach((_, i) => drawHighlights(i));
    const cue = props.activeCue;
    if (!cue || !props.follow || cue.seq === s.lastCueSeq) { s.lastCueSeq = cue?.seq ?? -1; return; }
    s.lastCueSeq = cue.seq;
    const page = cue.rects[0]?.page_index;
    if (page == null) return;
    const h = host.current!, el = s.els[page];
    if (!el) return;
    const target = el.querySelector<HTMLElement>(".hl:not(.hl-flash)");
    const y = target ? el.offsetTop + target.offsetTop : el.offsetTop;
    if (y < h.scrollTop + h.clientHeight * 0.15 || y > h.scrollTop + h.clientHeight * 0.7) {
      s.programmatic = performance.now() + 900;
      h.scrollTo({ top: Math.max(0, y - h.clientHeight * 0.3), behavior: "smooth" });
    }
    // eslint-disable-next-line
  }, [props.activeCue, props.follow]);

  useEffect(() => {
    const f = props.flash, s = st.current;
    if (!f) { s.rendered.forEach((_, i) => drawHighlights(i)); return; }
    const el = s.els[f.page_index], h = host.current!;
    if (!el) return;
    s.programmatic = performance.now() + 900;
    const r = s.rendered.get(f.page_index);
    let y = el.offsetTop;
    if (r && f.rects[0]) y += Math.min(vrect(r.viewport, f.rects[0])[1], vrect(r.viewport, f.rects[0])[3]) - h.clientHeight * 0.3;
    h.scrollTo({ top: Math.max(0, y) });
    void renderPage(f.page_index).then(() => drawHighlights(f.page_index));
    s.rendered.forEach((_, i) => drawHighlights(i));
    // eslint-disable-next-line
  }, [props.flash]);

  // ---- user scroll, visible page, selection
  useEffect(() => {
    const h = host.current!;
    let raf = 0;
    const onScroll = () => {
      if (performance.now() > st.current.programmatic) P.current.onUserScroll();
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => P.current.onVisiblePage(currentPage()));
    };
    const onSelect = async () => {
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || !sel.rangeCount || !h.contains(sel.anchorNode)) { P.current.onSelection(null); return; }
      const rects = [...sel.getRangeAt(0).getClientRects()].filter((r) => r.width > 1 && r.height > 1);
      const hit: { seq: number; sent: number; page: number }[] = [];
      for (const [i, r] of st.current.rendered) {
        const box = st.current.els[i].getBoundingClientRect();
        const mine = rects.filter((q) => q.bottom > box.top && q.top < box.bottom);
        if (!mine.length) continue;
        for (const t of await tokens(i)) {
          const [a, b, c, d] = vrect(r.viewport, [t[3], t[4], t[5], t[6]]);
          const cx = box.left + (a + c) / 2, cy = box.top + (b + d) / 2;
          if (mine.some((q) => cx >= q.left - 1 && cx <= q.right + 1 && cy >= q.top - 1 && cy <= q.bottom + 1)) hit.push({ seq: t[0], sent: t[1], page: i });
        }
      }
      if (!hit.length) { P.current.onSelection(null); return; }
      hit.sort((x, y) => x.seq - y.seq);
      P.current.onSelection({ tok_start: hit[0].seq, tok_end: hit[hit.length - 1].seq, sentence_seq: hit[0].sent, page_index: hit[0].page, text: sel.toString() });
    };
    h.addEventListener("scroll", onScroll, { passive: true });
    h.addEventListener("mouseup", onSelect);
    h.addEventListener("keyup", onSelect);
    return () => { h.removeEventListener("scroll", onScroll); h.removeEventListener("mouseup", onSelect); h.removeEventListener("keyup", onSelect); };
    // eslint-disable-next-line
  }, []);

  useImperativeHandle(ref, () => ({
    scrollToPage(i) {
      st.current.programmatic = performance.now() + 900;
      st.current.els[i]?.scrollIntoView({ block: "start" });
    },
    tokens,
    async rectsFor(page, a, b) {
      // one rectangle per token keeps wrapped passages tight; adjacent boxes visually merge
      return (await tokens(page)).filter((t) => t[0] >= a && t[0] <= b).map((t) => [t[3], t[4], t[5], t[6]]);
    },
  }));

  return <div ref={host} className="pdf-host" tabIndex={0} aria-label="Document pages" data-testid="pdf-host" />;
});
