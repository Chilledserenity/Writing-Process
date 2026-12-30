"""Runtime configuration. Everything is local; cloud features are OFF unless explicitly enabled."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path


def default_data_root() -> Path:
    env = os.environ.get("ISRE_DATA_ROOT")
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "ISRE" / "data"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "isre" / "data"


@dataclass
class Settings:
    data_root: Path = field(default_factory=default_data_root)
    host: str = "127.0.0.1"          # loopback only (SEC-01)
    port: int = 8765
    # Sandbox provider: "none" (default), "mock" (offline demo/tests) or "openai_compatible".
    provider: str = field(default_factory=lambda: os.environ.get("ISRE_PROVIDER", "none"))
    provider_base_url: str = field(default_factory=lambda: os.environ.get("ISRE_PROVIDER_BASE_URL", ""))
    provider_model: str = field(default_factory=lambda: os.environ.get("ISRE_PROVIDER_MODEL", ""))
    # Cloud use needs BOTH a non-loopback base URL and this explicit opt-in.
    cloud_opt_in: bool = field(default_factory=lambda: os.environ.get("ISRE_CLOUD_OPT_IN", "") == "yes")
    session_token_cap: int = field(default_factory=lambda: int(os.environ.get("ISRE_SESSION_TOKEN_CAP", "20000")))
    daily_token_cap: int = field(default_factory=lambda: int(os.environ.get("ISRE_DAILY_TOKEN_CAP", "100000")))
    # Dictation engine: "none" (typed notes only), "faster_whisper" (local) or "mock" (tests only).
    transcriber: str = field(default_factory=lambda: os.environ.get("ISRE_TRANSCRIBER", "none"))
    whisper_model: str = field(default_factory=lambda: os.environ.get("ISRE_WHISPER_MODEL", "base.en"))
    static_dir: Path | None = None

    @property
    def source_db(self) -> Path:
        return self.data_root / "library" / "source.sqlite"

    @property
    def corpus_db(self) -> Path:
        return self.data_root / "corpus" / "corpus.sqlite"

    def ensure_dirs(self) -> None:
        for sub in ("library", "corpus", "cache", "note-audio", "backups", "sandbox-exports", "exports"):
            (self.data_root / sub).mkdir(parents=True, exist_ok=True)

    def api_key(self) -> str | None:
        """Read at call time, backend-side only; never serialised or logged."""
        return os.environ.get("ISRE_PROVIDER_API_KEY") or None
