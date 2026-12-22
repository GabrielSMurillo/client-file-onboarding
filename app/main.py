"""HTTP API and demo page."""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from app import mapping, model
from app.broker import MAX_ATTEMPTS, LocalBroker
from app.pipeline import Pipeline, Rejected
from app.samples import SAMPLES

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    url = os.environ["DATABASE_URL"]
    with ConnectionPool(url, max_size=8, kwargs={"row_factory": dict_row}) as pool:
        with pool.connection() as db:
            db.execute((Path(__file__).parent / "schema.sql").read_text())
        app.state.pipeline = Pipeline(pool)
        app.state.broker = LocalBroker(
            app.state.pipeline.handle,
            app.state.pipeline.dead_letter,
            base_delay=float(os.getenv("RETRY_BASE_SECONDS", "1")),
        )
        yield
        app.state.broker.close()


app = FastAPI(title="Client File Onboarding", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

# Each visitor works in a workspace named by a random id that only their browser knows.
Workspace = Annotated[UUID, Header(alias="X-Workspace")]


class Submission(BaseModel):
    sample: str
    fail_times: int = Field(0, ge=0, le=MAX_ATTEMPTS)


class Choice(BaseModel):
    target: str | None
    date_format: str | None = None


class Approval(BaseModel):
    columns: list[Choice] = Field(max_length=200)


@app.exception_handler(Rejected)
def rejected(_: Request, error: Rejected):
    return JSONResponse({"detail": str(error)}, status_code=409)


@app.exception_handler(LookupError)
def missing(_: Request, error: LookupError):
    return JSONResponse({"detail": "Not found."}, status_code=404)


@app.get("/", include_in_schema=False)
def page():
    return FileResponse(STATIC / "index.html")


@app.get("/api/config")
def config():
    return {
        "samples": [{k: v for k, v in s.items() if k != "content"} for s in SAMPLES.values()],
        "targets": mapping.TARGETS,
        "date_targets": sorted(mapping.DATE_TARGETS),
        "date_formats": list(mapping.DATE_FORMATS),
        "max_attempts": MAX_ATTEMPTS,
        "model": model.enabled(),
    }


@app.get("/api/files")
def files(request: Request, workspace: Workspace):
    return request.app.state.pipeline.overview(str(workspace))


@app.post("/api/files", status_code=202)
def submit(request: Request, workspace: Workspace, body: Submission):
    # Only bundled samples: a public demo should not receive anyone's real records.
    sample = SAMPLES.get(body.sample)
    if not sample:
        raise HTTPException(404, "Unknown sample.")
    file_id, pending = request.app.state.pipeline.submit(
        str(workspace), sample["client"], sample["name"], sample["content"], body.fail_times
    )
    if pending:
        request.app.state.broker.publish(file_id)
    return {"id": file_id, "accepted": pending}


@app.get("/api/files/{file_id}")
def detail(request: Request, workspace: Workspace, file_id: UUID):
    return request.app.state.pipeline.detail(str(workspace), str(file_id))


@app.post("/api/files/{file_id}/approve", status_code=202)
def approve(request: Request, workspace: Workspace, file_id: UUID, body: Approval):
    choices = [c.model_dump() for c in body.columns]
    request.app.state.pipeline.approve(str(workspace), str(file_id), choices)
    request.app.state.broker.publish(str(file_id))
    return {"id": str(file_id)}


@app.post("/api/files/{file_id}/replay", status_code=202)
def replay(request: Request, workspace: Workspace, file_id: UUID):
    request.app.state.pipeline.replay(str(workspace), str(file_id))
    request.app.state.broker.publish(str(file_id))
    return {"id": str(file_id)}
