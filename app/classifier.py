"""Classification engine: case_type detection, severity, routing, summary, confidence.

This module orchestrates the in-memory rule engine. It is intentionally pure
(no I/O, no globals beyond pre-compiled rules) so it can be unit-tested without
spinning up FastAPI.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from . import safety
from .rules_config import (
    CASE_TYPE_TO_DEPARTMENT,
    CRITICAL_AMOUNT_THRESHOLD_BDT,
    RULES,
    SEVERITY_ORDER,
    bump_severity,
)


# --- Result type ---------------------------------------------------------------

@dataclass
class Classification:
    case_type: str
    severity: str
    department: str
    agent_summary: str
    confidence: float


# --- Amount extraction ---------------------------------------------------------

_AMOUNT_TRUNCATE = 20  # "capped to 20 chars" per PRD §8.4


def extract_amount(message: str) -> Optional[str]:
    """Return a short, capped amount string like "5000" or None."""
    m = RULES.amount_taka.search(message)
    if m:
        return m.group(1)[:_AMOUNT_TRUNCATE]
    m = RULES.amount_bdt.search(message)
    if m:
        return m.group(1)[:_AMOUNT_TRUNCATE]
    return None


def amount_value(message: str) -> Optional[int]:
    """Return the numeric amount in BDT if detectable, else None."""
    raw = extract_amount(message)
    try:
        return int(raw) if raw is not None else None
    except ValueError:
        return None


# --- Case-type detection (ordered, first match wins) -------------------------

def detect_case_type(message: str, locale: Optional[str]) -> str:
    """Return the first case_type whose compiled pattern matches ``message``.

    Locale influences nothing in the pattern itself because every rule already
    carries its Bengali equivalents (merged in ``rules_config``); ``locale`` is
    kept on the signature so a future locale-gated rule set is a one-line edit.
    """
    if not message or not message.strip():
        return "other"

    text = message.strip()
    for case_type, pattern, _default in RULES.case_rules:
        if pattern.search(text):
            return case_type
    return "other"


# --- Severity assessment -------------------------------------------------------

def assess_severity(case_type: str, message: str) -> str:
    """Compute severity using default + keyword boosts + amount threshold."""
    if case_type == "other":
        default = "low"
    else:
        default = next(
            (
                d
                for ct, _p, d in RULES.case_rules
                if ct == case_type
            ),
            "low",
        )

    severity = default

    # Phishing is always critical regardless of any other signal.
    if case_type == "phishing_or_social_engineering":
        severity = "critical"
        return severity

    # Generic critical-boost keywords (case_type specific weighting is implicit
    # via which keywords are common in each bucket).
    if RULES.severity_boost.search(message) or RULES.severity_boost_bn.search(message):
        severity = bump_severity(severity, "critical")


    # Numeric amount threshold for transfer / payment issues.
    if case_type in {"wrong_transfer", "payment_failed"}:
        amt = amount_value(message)
        if amt is not None and amt > CRITICAL_AMOUNT_THRESHOLD_BDT:
            severity = bump_severity(severity, "critical")

    return severity


# --- Department routing --------------------------------------------------------

def route_department(case_type: str, severity: str) -> str:
    """Return the primary owning department for the ticket."""
    return CASE_TYPE_TO_DEPARTMENT.get(case_type, "customer_support")


# --- Summary generation --------------------------------------------------------

_REASON_LIMIT = 80
_FIRST_SENTENCE_LIMIT = 140


def _first_sentence(text: str, limit: int = _FIRST_SENTENCE_LIMIT) -> str:
    """Return the first sentence of ``text`` shortened to ``limit`` chars."""
    if not text:
        return ""
    # Split on sentence-end punctuation; keep the first chunk.
    parts = re.split(r"(?<=[\.\!\?])\s+", text.strip(), maxsplit=1)
    first = parts[0] if parts else text.strip()
    first = re.sub(r"\s+", " ", first).strip()
    if len(first) > limit:
        first = first[: limit - 1].rstrip() + "\u2026"
    return first


def _reason_snippet(message: str) -> str:
    """First ~80 chars of the message, lightly cleaned (sanitize handles the rest)."""
    if not message:
        return ""
    cleaned = re.sub(r"\s+", " ", message).strip()
    if len(cleaned) > _REASON_LIMIT:
        cleaned = cleaned[: _REASON_LIMIT - 1].rstrip() + "\u2026"
    return cleaned


def build_summary(case_type: str, message: str) -> str:
    """Template-fill the agent summary, then run it through the safety sanitizer."""
    if case_type == "wrong_transfer":
        amount = extract_amount(message) or ""
        amount_clause = f" {amount} BDT" if amount else ""
        raw = (
            f"Customer reports sending{amount_clause} to a wrong recipient "
            f"and requests reversal."
        )
    elif case_type == "payment_failed":
        raw = (
            "Customer reports a failed payment; amount deducted but transaction "
            "not completed."
        )
    elif case_type == "refund_request":
        snippet = _reason_snippet(message)
        raw = (
            f"Customer requests a refund for a transaction; reason stated as "
            f"{snippet}."
        )
    elif case_type == "phishing_or_social_engineering":
        # PRD §8.4 mandates this exact template wording. The safety sanitizer
        # redacts the sensitive tokens in parentheses, so the final summary
        # reads "sensitive information ([sensitive])."
        raw = (
            "Customer reports a suspicious contact asking for sensitive "
            "information (OTP/PIN/password)."
        )
    else:  # other
        snippet = _first_sentence(message)
        raw = f"Customer reports an issue: {snippet}."

    return safety.sanitize(raw)


# --- Confidence scoring --------------------------------------------------------

def score_confidence(
    case_type: str,
    severity: str,
    message: str,
    locale: Optional[str],
) -> float:
    """Weighted confidence in [0.0, 1.0] per PRD section 8.5."""
    # Missing / empty message -> very low confidence.
    if not message or not message.strip():
        return 0.1

    # Base by case_type match strength.
    if case_type == "other":
        base = 0.3
    else:
        # We have a "full" match (case_type matched the combined EN+BN rule),
        # so treat as 0.9 per the PRD table. Partial-match nuance is future work.
        base = 0.9

    score = base

    # Severity signal bonus.
    if RULES.severity_boost.search(message):
        score += 0.1

    # Locale match bonus: rule patterns include BN tokens, so any bn/mixed
    # locale that triggered a match via BN keywords gets the bonus.
    if locale in {"bn", "mixed"} and _matched_bengali(message):
        score += 0.05
    elif locale == "en":
        score += 0.05

    # Amount extraction bonus.
    if extract_amount(message) is not None:
        score += 0.05

    return max(0.0, min(1.0, round(score, 2)))


def _matched_bengali(message: str) -> bool:
    """Return True if the matched case_type pattern found a Bengali keyword."""
    text = message or ""
    for case_type, pattern, _d in RULES.case_rules:
        if pattern.search(text):
            # Inspect the match to see if any Bengali-script char is present.
            m = pattern.search(text)
            if m and any("\u0980" <= ch <= "\u09ff" for ch in m.group(0)):
                return True
            return False
    return False


# --- Public entry point --------------------------------------------------------

def classify(message: str, locale: Optional[str]) -> Classification:
    """Run the full rule-engine pipeline and return a Classification."""
    if not message or not message.strip():
        # Empty / whitespace-only message: deterministic fallback per PRD.
        summary = safety.sanitize("Customer reports an issue: (no message provided).")
        return Classification(
            case_type="other",
            severity="low",
            department="customer_support",
            agent_summary=summary,
            confidence=0.1,
        )

    case_type = detect_case_type(message, locale)
    severity = assess_severity(case_type, message)
    department = route_department(case_type, severity)
    summary = build_summary(case_type, message)
    confidence = score_confidence(case_type, severity, message, locale)

    return Classification(
        case_type=case_type,
        severity=severity,
        department=department,
        agent_summary=summary,
        confidence=confidence,
    )