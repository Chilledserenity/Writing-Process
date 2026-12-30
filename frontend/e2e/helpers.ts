import { expect, type APIRequestContext, type Page } from "@playwright/test";

export const audioMs = (page: Page) => page.getByTestId("audio").evaluate((a: HTMLAudioElement) => Math.round(a.currentTime * 1000));
export const audioPaused = (page: Page) => page.getByTestId("audio").evaluate((a: HTMLAudioElement) => a.paused);
export const mode = (page: Page) => page.getByTestId("workspace").getAttribute("data-mode");

export async function openDemo(page: Page) {
  await page.goto("/");
  await page.getByTestId("load-demo").click();
  await page.getByTestId("workspace").waitFor();
  await page.waitForSelector('.pdf-page[data-rendered="1"]');
  await expect.poll(() => page.getByTestId("audio").evaluate((a: HTMLAudioElement) => a.readyState)).toBeGreaterThan(0);
}

/** Seek through the real timeline control (React-controlled range input). */
export async function seekTo(page: Page, ms: number) {
  await page.getByLabel("Timeline").evaluate((el: HTMLInputElement, v) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(el, String(v));
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }, ms);
  await expect.poll(() => audioMs(page)).toBeGreaterThanOrEqual(ms - 50);
}

export async function api(request: APIRequestContext) {
  const token = (await (await request.get("/api/session")).json()).token;
  const H = { "X-ISRE-Token": token };
  return {
    get: async (u: string) => (await request.get(u)).json(),
    post: async (u: string, data: unknown = {}) => (await request.post(u, { data, headers: H })).json(),
    put: async (u: string, data: unknown = {}) => (await request.put(u, { data, headers: H })).json(),
  };
}

export async function trackIds(page: Page, request: APIRequestContext) {
  const docId = new URL(page.url()).searchParams.get("doc")!;
  const doc = await (await request.get(`/api/documents/${docId}`)).json();
  return { docId, doc, matched: doc.tracks[0].id as string, mismatched: doc.tracks[1].id as string };
}
