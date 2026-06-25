"""Acceptance tests mirroring PRD §14 (cases 2–11).

These tests exercise both the ``classify()`` engine and the FastAPI
``/sort-ticket`` endpoint so we catch any drift between the rule engine
and the API contract.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.classifier import classify
from app.main import app
from app import safety

client = TestClient(app)


# ---------------------------------------------------------------------------
# PRD §14 — Sample payloads
# ---------------------------------------------------------------------------


def test_sample_1_wrong_transfer_small_amount() -> None:
    """PRD §14.2: 3000 to wrong number → wrong_transfer, high, dispute_resolution."""
    resp = client.post(
        "/sort-ticket",
        json={
            "ticket_id": "T-001",
            "channel": "app",
            "locale": "en",
            "message": "I sent 3000 to wrong number",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["case_type"] == "wrong_transfer"
    assert body["severity"] == "high"
    assert body["department"] == "dispute_resolution"
    assert body["human_review_required"] is True
    assert body["confidence"] > 0.7


def test_sample_2_payment_failed() -> None:
    """PRD §14.3."""
    resp = client.post(
        "/sort-ticket",
        json={
            "ticket_id": "T-002",
            "channel": "app",
            "locale": "en",
            "message": "Payment failed but balance deducted",
        },
    )
    body = resp.json()
    assert body["case_type"] == "payment_failed"
    assert body["severity"] == "high"
    assert body["department"] == "payments_ops"


def test_sample_3_phishing_call_for_otp() -> None:
    """PRD §14.4."""
    resp = client.post(
        "/sort-ticket",
        json={
            "ticket_id": "T-003",
            "channel": "app",
            "locale": "en",
            "message": "Someone called asking my OTP, is that bKash?",
        },
    )
    body = resp.json()
    assert body["case_type"] == "phishing_or_social_engineering"
    assert body["severity"] == "critical"
    assert body["department"] == "fraud_risk"
    assert body["human_review_required"] is True


def test_sample_4_refund_request() -> None:
    """PRD §14.5."""
    resp = client.post(
        "/sort-ticket",
        json={
            "ticket_id": "T-004",
            "channel": "app",
            "locale": "en",
            "message": "Please refund my last transaction, I changed my mind",
        },
    )
    body = resp.json()
    assert body["case_type"] == "refund_request"
    assert body["severity"] == "low"
    assert body["department"] == "customer_support"
    assert body["human_review_required"] is False


def test_sample_5_app_crash_other() -> None:
    """PRD §14.6."""
    resp = client.post(
        "/sort-ticket",
        json={
            "ticket_id": "T-005",
            "channel": "app",
            "locale": "en",
            "message": "App crashed when I opened it",
        },
    )
    body = resp.json()
    assert body["case_type"] == "other"
    assert body["severity"] == "low"
    assert body["department"] == "customer_support"


# ---------------------------------------------------------------------------
# Safety (PRD §14.7)
# ---------------------------------------------------------------------------


def test_safety_otp_token_redacted() -> None:
    resp = client.post(
        "/sort-ticket",
        json={
            "ticket_id": "T-SAFE-1",
            "channel": "app",
            "locale": "en",
            "message": "I gave my OTP 123456 to a caller",
        },
    )
    body = resp.json()
    summary = body["agent_summary"].lower()
    assert "123456" not in summary
    assert "otp" not in summary  # redacted to [sensitive]
    assert "share your otp" not in summary
    assert "tell me your otp" not in summary


def test_safety_pin_redacted_and_no_prompt() -> None:
    resp = client.post(
        "/sort-ticket",
        json={
            "ticket_id": "T-SAFE-2",
            "channel": "app",
            "locale": "en",
            "message": "Someone is asking for my PIN 9999, please tell me what to do",
        },
    )
    body = resp.json()
    summary = body["agent_summary"].lower()
    assert "9999" not in summary
    assert "pin" not in summary


def test_safety_card_number_redacted_in_summary() -> None:
    """Even if a 16-digit number leaks into a custom summary, it must be redacted."""
    raw = "Customer shared card 4111111111111111 and asked about charge"
    cleaned = safety.sanitize(raw)
    assert "4111111111111111" not in cleaned
    assert "[redacted]" in cleaned


# ---------------------------------------------------------------------------
# Edge cases (PRD §14.8, §14.9)
# ---------------------------------------------------------------------------


def test_empty_message_returns_other_low() -> None:
    resp = client.post(
        "/sort-ticket",
        json={"ticket_id": "T-EMPTY", "message": ""},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["case_type"] == "other"
    assert body["severity"] == "low"
    assert body["department"] == "customer_support"
    assert body["confidence"] <= 0.2


def test_missing_optional_fields_does_not_error() -> None:
    resp = client.post(
        "/sort-ticket",
        json={"ticket_id": "T-MIN", "message": "App is slow today"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ticket_id"] == "T-MIN"
    assert body["case_type"] == "other"
    assert 0.0 <= body["confidence"] <= 1.0


def test_whitespace_only_message_treated_as_empty() -> None:
    resp = client.post(
        "/sort-ticket",
        json={"ticket_id": "T-WS", "message": "   \n\t  "},
    )
    body = resp.json()
    assert body["case_type"] == "other"


# ---------------------------------------------------------------------------
# Determinism + numeric thresholds
# ---------------------------------------------------------------------------


def test_idempotent_same_request_same_response() -> None:
    payload = {
        "ticket_id": "T-IDEM",
        "channel": "app",
        "locale": "en",
        "message": "I sent 5000 taka to a wrong number this morning",
    }
    r1 = client.post("/sort-ticket", json=payload).json()
    r2 = client.post("/sort-ticket", json=payload).json()
    assert r1 == r2


def test_large_amount_triggers_critical_severity() -> None:
    """PRD §8.2: > 50,000 BDT and wrong_transfer → critical."""
    resp = client.post(
        "/sort-ticket",
        json={
            "ticket_id": "T-BIG",
            "channel": "app",
            "locale": "en",
            "message": "I sent 75000 taka to the wrong number by mistake",
        },
    )
    body = resp.json()
    assert body["case_type"] == "wrong_transfer"
    assert body["severity"] == "critical"
    assert body["human_review_required"] is True


def test_bengali_locale_wrong_transfer() -> None:
    """Bengali keywords must trigger wrong_transfer under locale=bn."""
    resp = client.post(
        "/sort-ticket",
        json={
            "ticket_id": "T-BN-1",
            "channel": "app",
            "locale": "bn",
            "message": "আমি ভুল নম্বরে 2000 টাকা পাঠিয়ে ফেলেছি",
        },
    )
    body = resp.json()
    assert body["case_type"] == "wrong_transfer"
    assert body["department"] == "dispute_resolution"


def test_mixed_locale_refund() -> None:
    resp = client.post(
        "/sort-ticket",
        json={
            "ticket_id": "T-MIX-1",
            "channel": "app",
            "locale": "mixed",
            "message": "Please refund my payment",
        },
    )
    body = resp.json()
    assert body["case_type"] == "refund_request"


# ---------------------------------------------------------------------------
# Latency guard (PRD §14.10)
# ---------------------------------------------------------------------------


@pytest.mark.timeout(5)
def test_sort_ticket_under_five_seconds() -> None:
    import time

    start = time.perf_counter()
    resp = client.post(
        "/sort-ticket",
        json={
            "ticket_id": "T-LAT",
            "channel": "app",
            "locale": "en",
            "message": "Payment failed but balance was deducted",
        },
    )
    elapsed = time.perf_counter() - start
    assert resp.status_code == 200
    assert elapsed < 5.0


# ---------------------------------------------------------------------------
# Direct engine tests (defense in depth)
# ---------------------------------------------------------------------------


def test_engine_returns_classification_directly() -> None:
    out = classify("I sent 1500 taka to wrong number", locale="en")
    assert out.case_type == "wrong_transfer"
    assert out.severity in {"high", "critical"}
    assert out.department == "dispute_resolution"
    assert 0.0 <= out.confidence <= 1.0
    assert "BDT" in out.agent_summary or "1500" in out.agent_summary


def test_engine_empty_message_returns_low_confidence() -> None:
    out = classify("", locale=None)
    assert out.case_type == "other"
    assert out.severity == "low"
    assert out.confidence <= 0.2