"""FastAPI application: routes, error handling, sanitized logging.

Endpoints:
  POST /events   feed identities only  -> ingest one event
  POST /answers  reader identities only -> payment terms with citations
  GET  /ready    no auth                -> database + schema readiness
"""

import json
import logging
import time
import uuid
from contextlib import asynccontextmanager

import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.answers import UnsupportedQuestion, answer_question
from app.auth import VISIBLE_TO_ROLE, Identity, load_token_map, require_feed, require_reader
from app.config import load_settings
from app.db import create_pool
from app.ingest import EventConflict, ingest_event
from app.migrate import latest_version
from app.schemas import AnswerIn, AnswerOut, EventIn, EventOut

logger = logging.getLogger("procuresync")


def log_event(**fields) -> None:
    """One JSON line per log entry. Callers must never pass secrets or document content."""
    logger.info(json.dumps(fields, separators=(",", ":")))


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    logging.basicConfig(level=settings.log_level, format="%(message)s")
    app.state.token_map = load_token_map()
    app.state.pool = create_pool(settings.database_url, settings.db_pool_max_size)
    log_event(msg="startup", pool_max_size=settings.db_pool_max_size)
    try:
        yield
    finally:
        app.state.pool.close()


app = FastAPI(title="ProcureSync", version="1.0.0", lifespan=lifespan)


# --------------------------------------------------------------------------- logging


@app.middleware("http")
async def request_log(request: Request, call_next):
    request_id = str(uuid.uuid4())
    started = time.perf_counter()
    response = await call_next(request)
    identity = getattr(request.state, "identity", None)
    log_event(
        msg="request",
        request_id=request_id,
        method=request.method,
        path=request.url.path,
        status=response.status_code,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
        identity=identity.name if identity else None,
    )
    response.headers["X-Request-ID"] = request_id
    return response


# --------------------------------------------------------------------------- errors


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Report where and why, but never echo the submitted values back.
    errors = [
        {"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
        for e in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={"detail": {"error": "invalid_request", "errors": errors}},
    )


@app.exception_handler(EventConflict)
async def event_conflict(request: Request, exc: EventConflict):
    return JSONResponse(
        status_code=409, content={"detail": {"error": exc.error, "message": exc.message}}
    )


@app.exception_handler(UnsupportedQuestion)
async def unsupported_question(request: Request, exc: UnsupportedQuestion):
    return JSONResponse(
        status_code=400,
        content={
            "detail": {
                "error": "unsupported_question",
                "message": "Only the question 'What are the payment terms?' is supported.",
            }
        },
    )


@app.exception_handler(psycopg.OperationalError)
async def database_unavailable(request: Request, exc: psycopg.OperationalError):
    log_event(msg="database_unavailable", path=request.url.path, error=type(exc).__name__)
    return JSONResponse(
        status_code=503,
        content={"detail": {"error": "database_unavailable", "message": "Retry later."}},
    )


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    # Log only the exception type: messages can contain SQL parameters.
    log_event(msg="unhandled_error", path=request.url.path, error=type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content={"detail": {"error": "internal_error", "message": "Unexpected error."}},
    )


# --------------------------------------------------------------------------- routes


@app.post("/events", response_model=EventOut)
def post_event(request: Request, event: EventIn, identity: Identity = Depends(require_feed)):
    with request.app.state.pool.connection(timeout=10) as conn:
        result = ingest_event(conn, identity.company_id, event)
    log_event(
        msg="event_ingested",
        company=identity.company_id,
        event_id=event.event_id,
        document_id=event.document_id,
        revision=event.revision,
        status=result.status,
    )
    return EventOut(
        status=result.status,
        event_id=event.event_id,
        document_id=event.document_id,
        revision=event.revision,
    )


@app.post("/answers", response_model=AnswerOut)
def post_answer(request: Request, body: AnswerIn, identity: Identity = Depends(require_reader)):
    with request.app.state.pool.connection(timeout=10) as conn:
        answer = answer_question(
            conn,
            identity.company_id,
            VISIBLE_TO_ROLE[identity.role],
            body.supplier,
            body.question,
        )
    # Status and count only: no supplier name, excerpt or cited line in logs.
    log_event(
        msg="answer",
        company=identity.company_id,
        role=identity.role,
        status=answer.status,
        citations=len(answer.citations),
    )
    return answer


REQUIRED_TABLES = ("companies", "events", "document_revisions", "current_documents")


@app.get("/ready")
def ready(request: Request):
    expected = latest_version()
    try:
        with request.app.state.pool.connection(timeout=5) as conn:
            with conn.transaction():
                missing = [
                    t
                    for t in REQUIRED_TABLES
                    if conn.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0] is None
                ]
                version = None
                if conn.execute("SELECT to_regclass('schema_migrations')").fetchone()[0]:
                    version = conn.execute("SELECT max(version) FROM schema_migrations").fetchone()[
                        0
                    ]
    except Exception as exc:  # pool timeout, network, auth...
        log_event(msg="not_ready", reason="database_unreachable", error=type(exc).__name__)
        return JSONResponse(
            status_code=503, content={"status": "not_ready", "reason": "database_unreachable"}
        )

    # ">=" (not "==") so an older release still reports ready after an additive
    # migration was applied - that is what makes an app-only rollback possible.
    if missing or version is None or version < expected:
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "reason": "schema_out_of_date",
                "schema_version": version,
                "expected_schema_version": expected,
                "missing_tables": missing,
            },
        )
    return {"status": "ready", "database": "ok", "schema_version": version}
