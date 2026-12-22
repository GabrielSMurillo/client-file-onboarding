"""Run the demo on an embedded Postgres, without Docker."""

import os
from pathlib import Path

import pgserver
import uvicorn

if __name__ == "__main__":
    server = pgserver.get_server(Path(__file__).parent / ".pgdata", cleanup_mode="stop")
    os.environ.setdefault("DATABASE_URL", server.get_uri())
    uvicorn.run("app.main:app", port=int(os.getenv("PORT", "8010")))
