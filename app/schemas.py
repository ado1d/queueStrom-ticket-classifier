"""Pydantic request/response schemas for the QueueStorm classifier API.

These models define the **public API contract** (PRD §7). Keep this file
in sync with the grader's expectations.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

CaseType = Literal[
    "wrong_transfer",
    "payment_failed",
    "refund_request",
    "phishing_or_social_engineering",
    "other",
]

Severity = Literal["low", "medium", "high", "critical"]

Department = Literal[
    "dispute_resolution",
    "payments_ops",
    "customer_support",
    "fraud_risk",
]


class TicketRequest(BaseModel):
    """Inbound payload for ``POST /sort-ticket``.

    Only ``ticket_id`` and ``message`` are mandatory per PRD §7.2 / §14.9.
    ``channel`` and ``locale`` default to ``None`` so callers may omit them.
    """

    model_config = ConfigDict(extra="allow")

    ticket_id: str = Field(..., min_length=1, description="Caller-supplied ticket id.")
    channel: Optional[str] = Field(
        default=None,
        description="Originating channel hint (app, web, ussd, …).",
    )
    locale: Optional[Literal["en", "bn", "mixed"]] = Field(
        default=None,
        description="Locale hint; influences rule matching.",
    )
    message: str = Field(
        default="",
        description="Raw customer message. Empty string is allowed.",
    )


class TicketResponse(BaseModel):
    """Outbound payload for ``POST /sort-ticket``."""

    ticket_id: str
    case_type: CaseType
    severity: Severity
    department: Department
    agent_summary: str
    human_review_required: bool
    confidence: float = Field(..., ge=0.0, le=1.0)


class HealthResponse(BaseModel):
    """Outbound payload for ``GET /health``."""

    status: Literal["ok"] = "ok"