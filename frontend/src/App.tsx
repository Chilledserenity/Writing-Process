import { useEffect, useState } from "react";
import { api } from "./api";
import { Library } from "./Library";
import { Workspace } from "./Workspace";

export function App() {
  const [session, setSession] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const [docId, setDocId] = useState<string | null>(() => new URLSearchParams(location.search).get("doc"));
  const [theme, setTheme] = useState(() => localStorage.getItem("isre.theme") ?? "light");
  const [size, setSize] = useState(() => Number(localStorage.getItem("isre.size") ?? 100));

  useEffect(() => { api.init().then(setSession).catch((e) => setError(e.message)); }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.fontSize = size + "%";
    localStorage.setItem("isre.theme", theme);
    localStorage.setItem("isre.size", String(size));
  }, [theme, size]);
  const [playTrack, setPlayTrack] = useState<string | null>(null);   // a track's Play button in the library
  const open = (id: string | null, trackId?: string) => {
    setPlayTrack(trackId ?? null);
    setDocId(id);
    history.replaceState(null, "", id ? `?doc=${id}` : location.pathname);
  };

  if (error) return <div className="center" role="alert">The local ISRE service is not reachable. Start it with the run script, then reload. ({error})</div>;
  if (!session) return <div className="center" role="status">Starting…</div>;
  return (
    <>
      {docId ? <Workspace key={docId} docId={docId} playTrackId={playTrack} session={session} onHome={() => open(null)} onOpen={open} /> : <Library session={session} onOpen={open} />}
      <div className="prefs" aria-label="Display settings">
        <button onClick={() => setTheme(theme === "light" ? "dark" : "light")} aria-label="Toggle light or dark theme">{theme === "light" ? "☾ Dark" : "☀ Light"}</button>
        <button onClick={() => setSize(Math.max(80, size - 10))} aria-label="Smaller text">A−</button>
        <button onClick={() => setSize(Math.min(160, size + 10))} aria-label="Larger text">A+</button>
      </div>
    </>
  );
}
