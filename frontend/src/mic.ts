/**
 * The single microphone gate. Exactly one consumer ("sandbox" push-to-talk or "note"
 * dictation) can hold the microphone; a second request is refused rather than shared.
 * The stream is closed (tracks stopped) as soon as the consumer releases it — the
 * microphone is never left silently open.
 */
export type MicConsumer = "sandbox" | "note";

class Mic {
  consumer: MicConsumer | null = null;
  private stream: MediaStream | null = null;
  private recorder: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private listeners = new Set<() => void>();

  subscribe(fn: () => void) { this.listeners.add(fn); return () => this.listeners.delete(fn); }
  private emit() {
    document.body.dataset.mic = this.consumer ?? "none";
    this.listeners.forEach((f) => f());
  }

  async start(consumer: MicConsumer): Promise<void> {
    if (this.consumer) throw new Error(`Microphone is already in use by ${this.consumer} mode.`);
    this.consumer = consumer;      // claimed synchronously: no race between two starters
    this.emit();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      if (this.consumer !== consumer) { stream.getTracks().forEach((t) => t.stop()); return; }   // released while waiting
      this.stream = stream;
      this.chunks = [];
      this.recorder = new MediaRecorder(stream);
      this.recorder.ondataavailable = (e) => { if (e.data.size) this.chunks.push(e.data); };
      this.recorder.start(1000);
    } catch (e) {
      this.consumer = null;
      this.emit();
      throw e;
    }
  }

  /** Audio captured so far (for a live partial transcript). */
  snapshot(): Blob | null {
    return this.chunks.length ? new Blob(this.chunks, { type: this.recorder?.mimeType || "audio/webm" }) : null;
  }

  async stop(): Promise<Blob | null> {
    const rec = this.recorder, stream = this.stream;
    this.recorder = null; this.stream = null;
    const had = this.consumer;
    this.consumer = null;
    this.emit();
    if (!rec || !had) { stream?.getTracks().forEach((t) => t.stop()); return null; }
    const type = rec.mimeType || "audio/webm";
    await new Promise<void>((resolve) => {
      if (rec.state === "inactive") return resolve();
      rec.onstop = () => resolve();
      rec.stop();
    });
    stream?.getTracks().forEach((t) => t.stop());
    const blob = this.chunks.length ? new Blob(this.chunks, { type }) : null;
    this.chunks = [];
    return blob;
  }
}

export const mic = new Mic();
