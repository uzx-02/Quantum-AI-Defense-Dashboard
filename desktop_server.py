"""Local-only Streamlit server entry point used by the Windows desktop shell."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import streamlit as st


def bundled_path(name: str) -> Path:
    """Return a file packaged by PyInstaller or a source-tree file in development."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local Quantum Dashboard server")
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()

    app = st.App(str(bundled_path("app.py")))
    app.run(
        config={
            "global.developmentMode": False,
            "server.address": "127.0.0.1",
            "server.port": args.port,
            "server.headless": True,
            "browser.gatherUsageStats": False,
            "server.fileWatcherType": "none",
        }
    )


if __name__ == "__main__":
    main()
