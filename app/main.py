"""FastAPI application entry point for the QueueStorm ticket classifier.

Endpoints:
    GET  /health         → liveness check
    POST /sort-ticket    → classify a single customer message (PRD §7.2)

The service is stateless; each request is independent and idempotent.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import JSONResponse

from . import __version__
from .classifier import classify as run_classify
from .schemas import HealthResponse, TicketRequest, TicketResponse

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

APP_PORT = int(os.environ.get("APP_PORT", "8000"))
LOG_LEVEL = os.environ.get("LOG_LEVEL", "info").upper()

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
log = logging.getLogger("queue_storm")

# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------

app = FastAPI(
    title="QueueStorm Ticket Classifier",
    version=__version__,
    description=(
        "Stateless rule-engine microservice that classifies a customer "
        "support ticket into case_type, severity, department, and an "
        "agent-safe summary."
    ),
)


@app.get("/health", response_model=HealthResponse, tags=["meta"])
async def health() -> HealthResponse:
    """Liveness probe — always 200 OK with ``{\"status\": \"ok\"}``."""
    return HealthResponse(status="ok")


@app.post(
    "/sort-ticket",
    response_model=TicketResponse,
    tags=["classifier"],
    status_code=status.HTTP_200_OK,
)
async def sort_ticket(payload: TicketRequest) -> TicketResponse:
    """Classify a single support ticket (PRD §7.2)."""
    message = (payload.message or "").strip()
    locale: Optional[str] = payload.locale

    result = run_classify(message, locale)

    human_review_required = (
        result.severity == "critical"
        or result.severity == "high"
        or result.case_type == "phishing_or_social_engineering"
    )

    response = TicketResponse(
        ticket_id=payload.ticket_id,
        case_type=result.case_type,  # type: ignore[arg-type]
        severity=result.severity,  # type: ignore[arg-type]
        department=result.department,  # type: ignore[arg-type]
        agent_summary=result.agent_summary,
        human_review_required=human_review_required,
        confidence=round(float(result.confidence), 2),
    )
    log.info(
        "classified ticket_id=%s case_type=%s severity=%s confidence=%.2f",
        payload.ticket_id,
        result.case_type,
        result.severity,
        float(result.confidence),
    )
    return response


@app.exception_handler(ValueError)
async def _value_error_handler(_request, exc: ValueError) -> JSONResponse:
    """Convert domain ValueErrors into 400 responses."""
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def _unhandled_exception_handler(_request, exc: Exception) -> JSONResponse:
    """Last-resort handler so we never leak a stack trace to the caller."""
    log.exception("unhandled exception: %s", exc)
    raise HTTPException(status_code=500, detail="internal error")


# ---------------------------------------------------------------------------
# Local dev entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=APP_PORT,
        log_level=LOG_LEVEL.lower(),
    )