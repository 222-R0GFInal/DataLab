"""Local dev launcher: binds the Python backend to a dedicated port and database."""

from __future__ import annotations

import os
import sys

os.environ.setdefault("METADATA_DB_PATH", "storage/metadata/py-workbench.sqlite")

import uvicorn  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PY_API_PORT", "8791"))

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="127.0.0.1", port=PORT, log_level="info")
