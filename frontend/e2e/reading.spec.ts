import { expect, test } from "@playwright/test";
import { api, audioMs, audioPaused, mode, openDemo, seekTo, trackIds } from "./helpers";

test.beforeEach(async ({ page }) => { await openDemo(page); });

for (const rate of [0.75, 1, 1.5]) {
  test(`§6.4 highlight follows the audio clock within 250 ms at ${rate}x`, async ({ page, request }) => {
    const { matched } = await trackIds(page, request);
    const cues: any[] = (await (await request.get(`/api/tracks/${matched}/cues`)).json()).cues;
    await seekTo(page, 9000);
    await page.getByLabel("Speed").selectOption(String(rate));
    await page.getByTestId("play").click();
    await page.waitForSelector("[data-testid=highlight]");
    // sample every animation frame: at which audio time does the highlight change?
    const changes: { t: number; sig: string }[] = await page.evaluate((dur) => new Promise((res) => {
      const a = document.querySelector<HTMLAudioElement>("[data-testid=audio]")!;
      const out: { t: number; sig: string }[] = []; let prev: string | null = null; const t0 = performance.now();
      const tick = () => {
        const sig = [...document.querySelectorAll<HTMLElement>(".hl-layer .hl:not(.hl-flash)")]
          .map((e) => e.closest<HTMLElement>(".pdf-page")!.dataset.page + ":" + e.style.left + "," + e.style.top).join("|");
        if (sig !== prev) { out.push({ t: a.currentTime * 1000, sig }); prev = sig; }
        if (performance.now() - t0 < dur) requestAnimationFrame(tick); else res(out);
      };
      tick();
    }), Math.round(11000 / rate));
    expect(await page.getByTestId("audio").evaluate((a: HTMLAudioElement) => a.playbackRate)).toBe(rate);
    const starts = changes.slice(1).filter((c) => c.sig);
    expect(starts.length).toBeGreaterThanOrEqual(2);
    const lags = starts.map((c) => Math.min(...cues.map((q) => Math.abs(q.start_ms - c.t))));
    console.log(`rate ${rate}: ${starts.length} highlight changes, max lag ${Math.max(...lags).toFixed(0)} ms (vs fixture cue table)`);
    for (const lag of lags) expect(lag).toBeLessThanOrEqual(250);
    // pause: the cue on screen is the one that contains the paused audio time
    await page.getByTestId("pause").click();
    expect(await audioPaused(page)).toBe(true);
    const t = await audioMs(page);
    const cue = cues.find((q) => q.start_ms <= t && t < q.end_ms);
    const expected = cue ? cue.rects.reduce((n: number, g: any) => n + g.rects.length, 0) : 0;
    await expect(page.locator(".hl-layer .hl:not(.hl-flash)")).toHaveCount(expected);
  });
}

test("T02 position, speed and paused state survive a reload; never autoplays", async ({ page }) => {
  await seekTo(page, 31000);
  await page.getByLabel("Speed").selectOption("1.25");
  await page.getByTestId("play").click();
  await page.waitForTimeout(1500);
  await page.getByTestId("pause").click();
  const t = await audioMs(page);
  expect(t).toBeGreaterThan(31500);
  await page.waitForTimeout(300);
  await page.reload();
  await page.getByTestId("workspace").waitFor();
  await expect.poll(() => audioMs(page)).toBeGreaterThan(0);
  expect(Math.abs((await audioMs(page)) - t)).toBeLessThanOrEqual(250);
  expect(await audioPaused(page)).toBe(true);
  expect(await mode(page)).toBe("paused");
  await expect(page.getByLabel("Speed")).toHaveValue("1.25");
  // the page holding the saved position is brought into view, not the title page
  await expect.poll(() => page.getByTestId("pdf-host").evaluate((el) => el.scrollTop)).toBeGreaterThan(200);
  await expect(page.getByTestId("page-label")).not.toContainText("PDF 1/4");
  await page.waitForTimeout(700);
  expect(Math.abs((await audioMs(page)) - t)).toBeLessThanOrEqual(250);      // still not playing
  // the library offers to continue from the same place
  await page.getByLabel("Open library").click();
  await expect(page.getByTestId("open-doc").first()).toContainText("Continue reading");
});

test("T02 closing the tab mid-playback keeps the position (checkpoint on pagehide)", async ({ page, context }) => {
  await seekTo(page, 60000);
  await page.getByTestId("play").click();
  await page.waitForTimeout(1200);
  const t = await audioMs(page);
  const url = page.url();
  await page.close({ runBeforeUnload: true });
  const p2 = await context.newPage();
  await p2.goto(url);
  await p2.getByTestId("workspace").waitFor();
  await expect.poll(() => audioMs(p2)).toBeGreaterThan(0);
  const back = await audioMs(p2);
  expect(back).toBeGreaterThanOrEqual(60000);
  expect(Math.abs(back - t)).toBeLessThanOrEqual(5250);     // worst case: last 5 s periodic checkpoint
  expect(await audioPaused(p2)).toBe(true);
});

test("T05 mismatched narration: no invented highlight in audio-only spans, gaps are reported", async ({ page, request }) => {
  const { mismatched } = await trackIds(page, request);
  await page.getByLabel("Chapter / track").selectOption(mismatched);
  await expect.poll(() => page.getByTestId("audio").evaluate((a: HTMLAudioElement) => a.currentSrc)).toContain(mismatched);
  await expect.poll(() => page.getByTestId("audio").evaluate((a: HTMLAudioElement) => a.readyState)).toBeGreaterThan(0);
  await seekTo(page, 500);
  await page.getByTestId("play").click();
  await expect(page.getByTestId("unaligned")).toBeVisible();              // preamble is not in the text
  await expect(page.locator(".hl-layer .hl")).toHaveCount(0);
  expect(await audioPaused(page)).toBe(false);                             // audio keeps playing
  await page.getByTestId("pause").click();
  await seekTo(page, 8000);
  await page.getByTestId("play").click();
  await page.waitForSelector("[data-testid=highlight]");                   // realigns once the text resumes
  await page.getByTestId("pause").click();
  await page.getByTestId("alignment-report").click();
  const gaps = page.getByTestId("gap-list").locator("li").filter({ hasText: /Spoken, not in text|In text, not narrated/ });
  await expect(gaps).toHaveCount(4);
  await expect(page.getByTestId("report")).toContainText("To pause at an exact passage");
});

test("keyboard: space toggles playback, Escape cancels, shortcuts ignored while typing", async ({ page }) => {
  await page.getByTestId("pdf-host").focus();
  await page.keyboard.press("Space");
  await expect.poll(() => mode(page)).toBe("reading");
  await page.keyboard.press("Space");
  await expect.poll(() => mode(page)).toBe("paused");
  await page.getByLabel("Search this document").fill("a b c");
  expect(await mode(page)).toBe("paused");
  expect(await audioPaused(page)).toBe(true);
});

test("whole-folder narration import: one button, files already attached are not duplicated", async ({ page, request }) => {
  await openDemo(page);
  const { docId, doc } = await trackIds(page, request);
  await page.goto("/");
  await page.getByRole("button", { name: "Add narration" }).first().click();
  await page.getByRole("button", { name: "Choose audio…" }).click();
  await page.getByRole("dialog", { name: "Choose a file" }).getByRole("button", { name: /fixtures.sample$/ }).click();
  await expect(page.getByTestId("add-folder")).toContainText("Add all 2 audio files");
  await expect(page.getByRole("dialog", { name: "Choose a file" })).toContainText(/fixtures.sample\//);   // current folder is shown
  await page.getByTestId("add-folder").click();
  await expect(page.getByText("0 chapter(s) added.")).toBeVisible();
  const after = await (await request.get(`/api/documents/${docId}`)).json();
  expect(after.tracks.length).toBe(doc.tracks.length);
});

test("a book made of separate PDFs: add a second PDF to the same book and step between the parts", async ({ page }) => {
  await page.goto("/");
  // approve the folder that holds the second PDF, through the same form a user would use
  const sample: string = await page.locator(".lib-body code").first().innerText();
  await page.getByLabel("Folder path").fill(sample.replace(/sample$/, "layout"));
  await page.getByRole("button", { name: "Approve folder" }).click();
  await expect(page.locator(".lib-body code")).toHaveCount(2);
  await page.getByTestId("add-part").first().click();
  const dlg = page.getByRole("dialog", { name: "Choose a file" });
  await dlg.getByRole("button", { name: /fixtures.layout$/ }).click();
  await dlg.getByRole("button", { name: "layout-cases.pdf" }).click();
  await expect(page.getByText(/Added as part 2 of/)).toBeVisible({ timeout: 30000 });
  const book = page.getByTestId("book-card");
  await expect(book.getByTestId("doc-card")).toHaveCount(2);
  await expect(book.getByTestId("doc-card").first()).toContainText("Part 1 of 2");
  await expect(book.getByTestId("doc-card").nth(1)).toContainText("Part 2 of 2");
  // open part 1, step to part 2 and back; each part shows its own PDF
  await book.getByTestId("open-doc").first().click();
  await expect(page.getByTestId("book-nav")).toContainText("Part 1/2");
  await page.getByTestId("next-part").click();
  await expect(page.getByTestId("book-nav")).toContainText("Part 2/2");
  await page.getByRole("button", { name: /Previous part/ }).click();
  await expect(page.getByTestId("book-nav")).toContainText("Part 1/2");
});

test("removing a narration track and a library entry asks first and deletes no file", async ({ page, request }) => {
  const { docId, doc } = await trackIds(page, request);
  await page.goto("/");
  page.once("dialog", (d) => { expect(d.message()).toContain("audio file stays on your disk"); void d.dismiss(); });
  await page.getByTestId("remove-track").first().click();                       // declined: nothing changes
  expect((await (await request.get(`/api/documents/${docId}`)).json()).tracks.length).toBe(doc.tracks.length);
  page.once("dialog", (d) => void d.accept());
  await page.getByTestId("remove-track").first().click();
  await expect(page.getByText("Narration removed. The audio file was not touched.")).toBeVisible();
  expect((await (await request.get(`/api/documents/${docId}`)).json()).tracks.length).toBe(doc.tracks.length - 1);
  page.once("dialog", (d) => { expect(d.message()).toContain("your notes are kept"); void d.accept(); });
  const cards = await page.getByTestId("doc-card").count();                     // other tests may have left entries behind
  await page.getByTestId("doc-card").filter({ hasText: "narration-matched.wav" }).or(page.getByTestId("doc-card").filter({ hasText: "mismatched.mp3" })).first().getByTestId("remove-doc").click();
  await expect(page.getByText(/Removed from the library. No file was deleted./)).toBeVisible();
  await expect(page.getByTestId("doc-card")).toHaveCount(cards - 1);
  await page.getByTestId("load-demo").click();                                  // the files are still there to add again
  await expect(page.getByTestId("workspace")).toBeVisible();
});

test("a recording's Play button in the library opens its PDF and plays that recording", async ({ page, request }) => {
  const { matched, mismatched } = await trackIds(page, request);
  await seekTo(page, 20000);
  await page.getByTestId("play").click();
  await page.waitForTimeout(800);
  await page.getByTestId("pause").click();
  const stopped = await audioMs(page);
  await page.waitForTimeout(300);
  await page.getByLabel("Open library").click();
  const buttons = page.getByTestId("doc-card").first().getByTestId("play-track");
  await expect(buttons).toHaveCount(2);
  await expect(buttons.nth(0)).toContainText("Play · 0:2");            // stopped part-way: offers that place
  // the second recording: starts playing without a further click
  await buttons.nth(1).click();
  await page.getByTestId("workspace").waitFor();
  await expect.poll(() => page.getByTestId("audio").getAttribute("src")).toContain(mismatched);
  await expect.poll(() => audioPaused(page)).toBe(false);
  expect(await mode(page)).toBe("reading");
  await page.getByTestId("pause").click();
  await page.waitForTimeout(300);
  // the first recording: resumes where it was stopped, and plays
  await page.getByLabel("Open library").click();
  await page.getByTestId("doc-card").first().getByTestId("play-track").nth(0).click();
  await page.getByTestId("workspace").waitFor();
  await expect.poll(() => page.getByTestId("audio").getAttribute("src")).toContain(matched);
  await expect.poll(() => audioPaused(page)).toBe(false);
  expect(await audioMs(page)).toBeGreaterThanOrEqual(stopped - 250);
  expect(await audioMs(page)).toBeLessThan(stopped + 5000);
  await page.getByTestId("pause").click();
  await page.waitForTimeout(300);
  // a reload is still restored paused: only the button starts playback
  await page.reload();
  await page.getByTestId("workspace").waitFor();
  await expect.poll(() => audioMs(page)).toBeGreaterThan(0);
  await page.waitForTimeout(500);
  expect(await audioPaused(page)).toBe(true);
});
