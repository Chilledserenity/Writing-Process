import { expect, test } from "@playwright/test";
import { audioMs, audioPaused, mode, openDemo, seekTo } from "./helpers";

const AI_SENTINEL = "E2E-SANDBOX-SENTINEL-5519";
test.beforeEach(async ({ page }) => { await openDemo(page); });

test("T08 ask -> discuss -> browse elsewhere -> resume at the exact frozen position", async ({ page }) => {
  await seekTo(page, 40000);
  await page.getByTestId("play").click();
  await page.waitForSelector("[data-testid=highlight]");
  await page.waitForTimeout(1200);
  const t0 = performance.now();
  await page.getByTestId("ask").click();
  await expect.poll(() => audioPaused(page)).toBe(true);
  console.log(`pause after Ask observed within ${(performance.now() - t0).toFixed(0)} ms (includes test overhead)`);
  const frozen = await audioMs(page);
  await expect(page.getByTestId("frozen-anchor")).toBeVisible();
  await expect(page.getByLabel("Chapter / track")).toBeDisabled();        // the place is held: no track change or seek
  await expect(page.getByTestId("transport-locked")).toContainText("locked while the sandbox");
  expect(await mode(page)).toMatch(/^sandbox/);
  await page.getByTestId("question").fill("What does returning to the page mean?");
  await page.getByTestId("send").click();
  const reply = page.getByTestId("ai-reply").last();
  await expect(reply).toContainText("Mock interlocutor");
  await expect(reply).toContainText("not part of your notes");
  expect(await audioPaused(page)).toBe(true);
  // browse: open a cited passage, then scroll far away
  await reply.getByTestId("citation").first().click();
  await expect(page.locator(".hl-flash").first()).toBeVisible();
  await page.getByTestId("pdf-host").evaluate((el) => el.scrollTo(0, 0));
  await page.waitForTimeout(400);
  expect(await audioMs(page)).toBe(frozen);                                // nothing moved the audio clock
  await expect(page.getByTestId("return-to-narration")).toBeVisible();
  await page.getByTestId("sandbox-resume").click();
  await expect.poll(() => audioPaused(page)).toBe(false);
  const resumed = await audioMs(page);
  expect(resumed - frozen).toBeGreaterThanOrEqual(0);
  expect(resumed - frozen).toBeLessThanOrEqual(250);
  expect(await mode(page)).toBe("reading");
  await page.getByTestId("pause").click();
});

test("T09 fabricated citations are visibly rejected in the UI", async ({ page }) => {
  await seekTo(page, 40000);
  await page.getByTestId("ask").click();
  await page.getByTestId("question").fill("/mock fake-citation");
  await page.getByTestId("send").click();
  const reply = page.getByTestId("ai-reply").last();
  await expect(reply.getByTestId("citation-rejected")).toContainText("unknown evidence");
  await expect(reply.locator(".cite-warn")).toHaveCount(1);
  await expect(reply.getByTestId("warnings")).toContainText("unverified paraphrase");
});

test("T10 provider failure leaves reading usable", async ({ page }) => {
  await seekTo(page, 20000);
  await page.getByTestId("ask").click();
  await page.getByTestId("question").fill("/mock fail");
  await page.getByTestId("send").click();
  await expect(page.getByTestId("sandbox")).toContainText("Reading and notes are unaffected");
  await page.getByTestId("sandbox-resume").click();
  await expect.poll(() => audioPaused(page)).toBe(false);
  expect(Math.abs((await audioMs(page)) - 20000)).toBeLessThanOrEqual(400);
  await page.getByTestId("pause").click();
});

test("T11/T12 typed note is saved at the frozen anchor; sandbox text never reaches notes, storage or export", async ({ page }) => {
  await seekTo(page, 50000);
  await page.getByTestId("play").click();
  await page.waitForTimeout(800);
  await page.getByTestId("ask").click();
  await expect.poll(() => audioPaused(page)).toBe(true);
  const frozen = await audioMs(page);
  await page.getByTestId("question").fill(`/mock sentinel ${AI_SENTINEL} says the assistant`);
  await page.getByTestId("send").click();
  await expect(page.getByTestId("ai-reply").last()).toContainText(AI_SENTINEL);
  // explicit mode switch into notes; the assistant has no part in it
  await page.getByTestId("note").click();
  await expect.poll(() => mode(page)).toBe("note_review");
  await expect(page.getByTestId("note-text")).toHaveValue("");            // nothing pre-filled from the dialogue
  await page.getByTestId("note-text").fill("E2E my own remark about returning to the page.");
  await page.getByTestId("save-note-resume").click();
  await expect.poll(() => audioPaused(page)).toBe(false);
  const resumed = await audioMs(page);
  expect(resumed - frozen).toBeGreaterThanOrEqual(0);
  expect(resumed - frozen).toBeLessThanOrEqual(250);
  await page.getByTestId("pause").click();
  const item = page.getByTestId("note-item").filter({ hasText: "E2E my own remark" });
  await expect(item).toContainText("p. 2");
  await expect(page.getByTestId("notes")).not.toContainText(AI_SENTINEL);
  const stores = await page.evaluate(async () => JSON.stringify([{ ...localStorage }, { ...sessionStorage },
    (await indexedDB.databases?.()) ?? [], await caches.keys()]));
  expect(stores).not.toContain("SENTINEL");
  const [dl] = await Promise.all([page.waitForEvent("download"), page.getByTestId("export-md").click()]);
  const fs = await import("node:fs/promises");
  const md = await fs.readFile(await dl.path(), "utf-8");
  expect(md).toContain("E2E my own remark");
  expect(md).not.toContain(AI_SENTINEL);
  // after a reload the dialogue is gone (ephemeral), the note is still there
  await page.reload();
  await page.getByTestId("workspace").waitFor();
  expect(await page.content()).not.toContain(AI_SENTINEL);
});

test("T08 one microphone consumer: dictation takes the mic exclusively and releases it", async ({ page }) => {
  await seekTo(page, 20000);
  await page.getByTestId("play").click();
  await page.waitForTimeout(600);
  await page.getByTestId("ask").click();
  await expect.poll(() => audioPaused(page)).toBe(true);
  const frozen = await audioMs(page);
  expect(await page.evaluate(() => document.body.dataset.mic ?? "none")).toBe("none");   // no always-listening mic
  await page.getByRole("tab", { name: /My Notes/ }).click();
  await page.getByTestId("dictate-note").click();
  await expect(page.getByTestId("recording")).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.body.dataset.mic)).toBe("note");
  expect(await mode(page)).toBe("note_recording");
  expect(await audioPaused(page)).toBe(true);
  await expect(page.getByTestId("ask")).toBeDisabled();
  await page.getByRole("tab", { name: /AI Sandbox/ }).click();
  await expect(page.getByTestId("send")).toBeDisabled();                  // assistant cannot be addressed while recording
  await page.getByRole("tab", { name: /My Notes/ }).click();
  await page.waitForTimeout(1300);
  await page.getByTestId("stop-recording").click();
  await expect(page.getByTestId("original-transcript")).toHaveText("mock dictation transcript with a deliberate eror");
  await expect.poll(() => page.evaluate(() => document.body.dataset.mic)).toBe("none");
  await page.getByTestId("note-text").fill("mock dictation transcript with a deliberate error (corrected by me)");
  await page.getByTestId("save-note").click();
  await expect.poll(() => mode(page)).toBe("paused");
  expect(await audioMs(page)).toBe(frozen);
  const item = page.getByTestId("note-item").filter({ hasText: "corrected by me" });
  await expect(item).toContainText("dictated");
  await item.getByRole("button", { name: "History" }).click();
  await expect(page.getByRole("dialog", { name: "Note history" })).toContainText("deliberate eror");   // raw transcript retained
});
