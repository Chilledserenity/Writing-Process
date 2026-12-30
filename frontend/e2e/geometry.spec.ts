import { expect, test } from "@playwright/test";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { api } from "./helpers";

const layoutDir = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..", "fixtures", "layout");
const CASES = [[0, "two-column page"], [1, "cropped page (CropBox inset)"], [2, "rotated page (/Rotate 90)"]] as const;

/** Overlay rectangles are checked two independent ways: (1) against pdf.js's own text layer
 *  boxes, (2) against the rendered canvas pixels (there must be ink under every word box). */
test("T03 highlight geometry is correct on two-column, cropped and rotated pages at several zooms", async ({ page, request }) => {
  const a = await api(request);
  await a.post("/api/roots", { path: layoutDir });
  const reg = await a.post("/api/documents/register", { path: resolve(layoutDir, "layout-cases.pdf") });
  if (reg.job_id) await expect.poll(async () => (await a.get(`/api/jobs/${reg.job_id}`)).status, { timeout: 30000 }).toBe("done");
  const doc = await a.get(`/api/documents/${reg.document_id}`);
  expect(doc.pages.map((p: any) => p.status)).toEqual(["native_ok", "native_ok", "native_ok", "no_text_confirmed", "needs_review"]);

  await page.goto(`/?doc=${reg.document_id}`);
  await page.getByTestId("workspace").waitFor();
  for (const zoom of ["fit", "in", "in"]) {
    if (zoom === "in") await page.getByLabel("Zoom in").click();
    for (const [pi, name] of CASES) {
      const toks = (await a.get(`/api/documents/${reg.document_id}/pages/${pi}/tokens`)).tokens.filter((t: any) => t[2] === "body");
      const sentence = toks[Math.floor(toks.length / 2)][1];
      const range = toks.filter((t: any) => t[1] === sentence);
      const ev = await a.get(`/api/evidence/ev.${doc.extraction.id}.${range[0][0]}.${range[range.length - 1][0]}?version_id=${doc.version.id}`);
      const words = ev.text.split(/\s+/).filter((w: string) => /^[A-Za-z]{4,}$/.test(w)).slice(0, 3).join(" ");
      await page.getByLabel("Search this document").fill(words);
      await page.getByRole("button", { name: "Search", exact: true }).click();
      await page.getByRole("region", { name: "Search results" }).locator("li").filter({ hasText: ev.text.slice(0, 30) }).first().getByRole("button").click();
      const sel = `.pdf-page[data-page="${pi}"]`;
      await page.waitForSelector(`${sel}[data-rendered="1"] .hl-flash`);
      await page.waitForSelector(`${sel} .textLayer span`);
      const r = await page.evaluate((sel) => {
        const pg = document.querySelector<HTMLElement>(sel)!;
        const canvas = pg.querySelector("canvas")!;
        const ctx = canvas.getContext("2d")!;
        const cb = canvas.getBoundingClientRect();
        const k = canvas.width / cb.width;
        const spans = [...pg.querySelectorAll<HTMLElement>(".textLayer span")].filter((s) => s.textContent!.trim()).map((s) => s.getBoundingClientRect());
        return [...pg.querySelectorAll<HTMLElement>(".hl-flash")].map((h) => {
          const b = h.getBoundingClientRect();
          const cy = (b.top + b.bottom) / 2;
          const inSpan = spans.some((s) => cy >= s.top - 1 && cy <= s.bottom + 1 && b.left >= s.left - 6 && b.right <= s.right + 6);
          const img = ctx.getImageData(Math.round((b.left - cb.left) * k), Math.round((b.top - cb.top) * k), Math.max(1, Math.round(b.width * k)), Math.max(1, Math.round(b.height * k))).data;
          let dark = 0;
          for (let i = 0; i < img.length; i += 4) if (img[i] + img[i + 1] + img[i + 2] < 384) dark++;
          return { inSpan, ink: dark / (img.length / 4), w: b.width, h: b.height, inside: b.left >= cb.left - 2 && b.right <= cb.right + 2 && b.top >= cb.top - 2 && b.bottom <= cb.bottom + 2 };
        });
      }, sel);
      expect(r.length, `${name}: word boxes`).toBe(range.length);
      for (const box of r) {
        expect(box.inside, `${name}: box inside page`).toBe(true);
        expect(box.inSpan, `${name}: box matches a text-layer line`).toBe(true);
        expect(box.ink, `${name}: ink under box`).toBeGreaterThan(0.04);
        expect(box.w).toBeGreaterThan(box.h * 0.3);          // upright word boxes, not sideways
      }
      console.log(`${name} @ zoom ${zoom}: ${r.length} word boxes verified, min ink ${(Math.min(...r.map((b) => b.ink)) * 100).toFixed(0)}%`);
    }
  }
  // pages without usable text are labelled, not silently treated as searchable
  await page.getByLabel("Search this document").fill("scanned");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByRole("region", { name: "Search results" })).toContainText("1 page(s) could not be searched");
});
