"""Backup and restore (§10.3). Snapshots use SQLite's online backup API. Originals (PDF/audio)
are NOT copied; the manifest lists them with hashes so they can be relinked after a move."""
from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import __version__


def create_backup(core, dest_parent: Path | None = None) -> dict:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = (dest_parent or core.settings.data_root / "backups") / f"isre-backup-{stamp}"
    dest.mkdir(parents=True, exist_ok=False)
    core.source.backup_to(dest / "source.sqlite")
    core.corpus.backup_to(dest / "corpus.sqlite")
    audio_src = core.settings.data_root / "note-audio"
    n_audio = 0
    if audio_src.is_dir() and any(audio_src.iterdir()):
        shutil.copytree(audio_src, dest / "note-audio")
        n_audio = sum(1 for _ in (dest / "note-audio").iterdir())
    originals = [dict(r) for r in core.source.q(
        "SELECT d.title, v.sha256, v.size, 'pdf' kind, (SELECT path FROM path_alias a WHERE a.version_id=v.id ORDER BY is_primary DESC LIMIT 1) path "
        "FROM document_version v JOIN document d ON d.id=v.document_id")]
    originals += [dict(r) for r in core.source.q("SELECT chapter_label title, sha256, size, 'audio' kind, path FROM audio_track")]
    manifest = {"format": "isre-backup/1", "app_version": __version__, "created_at": stamp,
                "contains": ["source.sqlite (metadata, extraction, alignment, progress)", "corpus.sqlite (notes and revisions)"]
                            + (["note-audio/"] if n_audio else []),
                "not_included": "Original PDFs and audio are not copied. Relink them by hash using the list below.",
                "counts": {"notes": core.corpus.one("SELECT COUNT(*) FROM note")[0],
                           "note_revisions": core.corpus.one("SELECT COUNT(*) FROM note_revision")[0],
                           "documents": core.source.one("SELECT COUNT(*) FROM document")[0], "note_audio_files": n_audio},
                "originals": originals}
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"path": str(dest), "manifest": manifest}


def restore_backup(src: Path, new_data_root: Path) -> dict:
    """Restore into a NEW, empty data root. Existing data is never overwritten."""
    src, new_data_root = Path(src), Path(new_data_root)
    manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
    if new_data_root.exists() and any(new_data_root.iterdir()):
        raise SystemExit(f"Refusing to restore into a non-empty folder: {new_data_root}")
    for name, sub in (("source.sqlite", "library"), ("corpus.sqlite", "corpus")):
        con = sqlite3.connect(src / name)
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        con.close()
        if ok != "ok":
            raise SystemExit(f"Backup file {name} failed its integrity check; nothing was restored.")
        (new_data_root / sub).mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / name, new_data_root / sub / name)
    if (src / "note-audio").is_dir():
        shutil.copytree(src / "note-audio", new_data_root / "note-audio")
    return {"restored_to": str(new_data_root), "counts": manifest["counts"]}
