"""HTTP API and demo page."""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from app import mapping, model, push
from app.broker import MAX_ATTEMPTS, LocalBroker, PubSubBroker
from app.limits import WINDOW_SECONDS, RateLimiter, visitor_address
from app.pipeline import Pipeline, Rejected
from app.samples import SAMPLES, build

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    url = os.environ["DATABASE_URL"]
    # The check replaces connections that a hosted database closed while it was suspended.
    with ConnectionPool(
        url,
        min_size=1,
        max_size=8,
        # Hosted poolers share connections between clients, which breaks prepared statements.
        kwargs={"row_factory": dict_row, "prepare_threshold": None},
        check=ConnectionPool.check_connection,
    ) as pool:
        with pool.connection() as db:
            db.execute((Path(__file__).parent / "schema.sql").read_text())
        app.state.pipeline = Pipeline(pool)
        app.state.limiter = RateLimiter(
            reads=int(os.getenv("READS_PER_MINUTE", "600")),
            writes=int(os.getenv("WRITES_PER_MINUTE", "60")),
        )
        app.state.push_verifier = None
        if topic := os.getenv("PUBSUB_TOPIC"):
            app.state.push_verifier = push.PushVerifier(
                os.environ["PUSH_AUDIENCE"], os.environ["PUSH_SERVICE_ACCOUNT"]
            )
            app.state.broker = PubSubBroker(topic)
        else:
            app.state.broker = LocalBroker(
                app.state.pipeline.handle,
                app.state.pipeline.dead_letter,
                base_delay=float(os.getenv("RETRY_BASE_SECONDS", "1")),
            )
        yield
        app.state.broker.close()


app = FastAPI(title="Client File Onboarding", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(push.router)

# Each visitor works in a workspace named by a random id that only their browser knows.
Workspace = Annotated[UUID, Header(alias="X-Workspace")]


class Recipe(BaseModel):
    headers: Literal["english", "spanish", "abbreviated", "meaningless"] = "english"
    dates: Literal["month_first", "day_first", "year_first", "ambiguous"] = "month_first"
    problems: set[Literal["impossible_date", "missing_id", "repeated_id", "broken_email"]] = set()
    extra_column: bool = False
    month: int = Field(1, ge=1, le=12)

    def file(self) -> dict:
        return build(**self.model_dump() | {"problems": sorted(self.problems)})


class Submission(BaseModel):
    """Either the id of a bundled sample or a recipe for a generated file."""

    sample: str | None = None
    recipe: Recipe | None = None
    fail_times: int = Field(0, ge=0, le=MAX_ATTEMPTS)


class Choice(BaseModel):
    target: str | None
    date_format: str | None = None


class Approval(BaseModel):
    columns: list[Choice] = Field(max_length=200)


@app.middleware("http")
async def limit_requests(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        kind = "read" if request.method in ("GET", "HEAD") else "write"
        if not request.app.state.limiter.allow(visitor_address(request), kind):
            return JSONResponse(
                {"detail": "Too many requests. Wait a minute and try again."},
                status_code=429,
                headers={"Retry-After": str(WINDOW_SECONDS)},
            )
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        # Browsers must ask before reusing a file, or a deploy mixes old and new page code.
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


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
    # No uploads: a public demo should not receive anyone's real records.
    sample = body.recipe.file() if body.recipe else SAMPLES.get(body.sample)
    if not sample:
        raise HTTPException(404, "Unknown sample.")
    file_id, pending = request.app.state.pipeline.submit(
        str(workspace), sample["client"], sample["name"], sample["content"], body.fail_times
    )
    if pending:
        request.app.state.broker.publish(file_id)
    return {"id": file_id, "accepted": pending}


@app.post("/api/preview")
def preview(recipe: Recipe):
    lines = recipe.file()["content"].splitlines()
    return {"lines": lines[:21], "rows": len(lines) - 1}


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


@app.post("/api/files/{file_id}/redeliver", status_code=202)
def redeliver(request: Request, workspace: Workspace, file_id: UUID):
    """Deliver the same message again, as an at-least-once queue sometimes does."""
    request.app.state.pipeline.check_loaded(str(workspace), str(file_id))
    request.app.state.broker.publish(str(file_id))
    return {"id": str(file_id)}
