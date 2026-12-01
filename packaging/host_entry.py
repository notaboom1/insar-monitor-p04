"""Desktop entry point for the local InSAR Monitor web application."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import threading
import webbrowser

import uvicorn
from insar_monitor.api import app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run InSAR Monitor locally")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    data_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "InSAR Monitor" / "data"
    os.environ.setdefault("INSAR_DATA_DIR", str(data_dir))
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(f"http://{args.host}:{args.port}/ui")).start()
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
