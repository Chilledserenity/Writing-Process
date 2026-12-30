import { useState } from "react";

export interface KeyMap { playPause: string; ask: string; note: string; resume: string; back: string; forward: string; follow: string }
export const DEFAULT_KEYS: KeyMap = { playPause: "Space", ask: "a", note: "n", resume: "r", back: "ArrowLeft", forward: "ArrowRight", follow: "f" };
const LABELS: Record<keyof KeyMap, string> = { playPause: "Play / pause", ask: "Ask (open sandbox)", note: "Type a note", resume: "Resume reading",
  back: "Back 10 s", forward: "Forward 10 s", follow: "Toggle follow" };

// Only UI preferences are ever written to browser storage — never dialogue or note content.
export function loadKeys(): KeyMap {
  try { return { ...DEFAULT_KEYS, ...JSON.parse(localStorage.getItem("isre.keys") ?? "{}") }; } catch { return DEFAULT_KEYS; }
}

export function ShortcutsDialog({ keys, onChange, onClose, defaults }: { keys: KeyMap; onChange(k: KeyMap): void; onClose(): void; defaults: KeyMap }) {
  const [capturing, setCapturing] = useState<keyof KeyMap | null>(null);
  const set = (k: KeyMap) => { localStorage.setItem("isre.keys", JSON.stringify(k)); onChange(k); };
  return (
    <div className="dialog" role="dialog" aria-label="Keyboard shortcuts">
      <h2>Keyboard shortcuts</h2>
      <p className="muted">Shortcuts are ignored while you are typing. Esc always stops the microphone and the assistant.</p>
      <table><tbody>
        {(Object.keys(LABELS) as (keyof KeyMap)[]).map((a) => (
          <tr key={a}><td>{LABELS[a]}</td><td>
            <button onClick={() => setCapturing(a)} onKeyDown={(e) => {
              if (capturing !== a || e.key === "Escape" || e.key === "Tab") return;
              e.preventDefault(); e.stopPropagation();
              set({ ...keys, [a]: e.key === " " ? "Space" : e.key.length === 1 ? e.key.toLowerCase() : e.key });
              setCapturing(null);
            }}>{capturing === a ? "Press a key…" : keys[a]}</button>
          </td></tr>))}
      </tbody></table>
      <button onClick={() => set(defaults)}>Restore defaults</button> <button onClick={onClose}>Close</button>
    </div>
  );
}
