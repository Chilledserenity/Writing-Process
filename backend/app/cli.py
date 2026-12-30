"""Command line entry point.

    python -m backend.app.cli serve [--port 8765] [--data-root DIR]
    python -m backend.app.cli backup [--dest DIR]
    python -m backend.app.cli restore --from BACKUP_DIR --data-root NEW_EMPTY_DIR
    python -m backend.app.cli check
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .config import Settings


def load_dotenv(path: Path) -> list[str]:
    """Read KEY=VALUE lines from a local, git-ignored .env file into the process environment.
    Existing environment variables win. Values are never printed or logged."""
    import os
    loaded = []
    if not path.is_file():
        return loaded
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k.startswith("ISRE_") and v and k not in os.environ:
            os.environ[k] = v
            loaded.append(k)
    return loaded


def build_uvicorn_config(app, settings: Settings) -> dict:
    """Host is fixed to loopback (SEC-01). access_log is off because request lines could
    contain search text (SEC-04)."""
    return {"app": app, "host": "127.0.0.1", "port": settings.port, "access_log": False, "log_level": "warning"}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="isre")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--data-root")
    b = sub.add_parser("backup")
    b.add_argument("--dest")
    b.add_argument("--data-root")
    r = sub.add_parser("restore")
    r.add_argument("--from", dest="src", required=True)
    r.add_argument("--data-root", required=True)
    c = sub.add_parser("check")
    c.add_argument("--data-root")
    args = ap.parse_args(argv)
    load_dotenv(Path(__file__).resolve().parent.parent.parent / ".env")
    settings = Settings()
    if getattr(args, "data_root", None) and args.cmd != "restore":
        settings.data_root = Path(args.data_root)

    if args.cmd == "serve":
        import uvicorn
        from .server import create_app
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
        settings.port = args.port
        print(f"ISRE running at http://127.0.0.1:{args.port}  (loopback only; data: {settings.data_root})")
        uvicorn.run(**build_uvicorn_config(create_app(settings), settings))
    elif args.cmd == "restore":
        from .backup import restore_backup
        print(json.dumps(restore_backup(Path(args.src), Path(args.data_root)), indent=1))
    else:
        from .server import Core
        core = Core(settings)
        try:
            if args.cmd == "backup":
                from .backup import create_backup
                res = create_backup(core, Path(args.dest) if args.dest else None)
                print(json.dumps({"path": res["path"], "counts": res["manifest"]["counts"]}, indent=1))
            else:
                ok = core.source.integrity_ok() and core.corpus.integrity_ok()
                print(json.dumps({"integrity_ok": ok, "data_root": str(settings.data_root)}, indent=1))
                sys.exit(0 if ok else 1)
        finally:
            core.close()


if __name__ == "__main__":
    main()
