"""Safety sanitizer for ``agent_summary`` text (PRD §10).

Runs after template generation and is the **only** place that decides what
ends up in the agent-facing summary. The classifier MUST NEVER emit a
summary that asks a customer to share PIN / OTP / password / card numbers,
and MUST redact any sensitive token that slips into the template.

Defense in depth: even if a future template change leaks a token, this
function strips it.
"""
from __future__ import annotations

import re
from typing import Iterable

# Tokens that must NEVER appear unredacted in the summary.
_SENSITIVE_KEYWORDS = [
    "otp",
    "pin",
    "password",
    "secret code",
    "secret",
    "cvv",
    "cvc",
    "passcode",
]

# Compiled regexes ------------------------------------------------------------

# Match any of the sensitive tokens as a whole word, case-insensitive,
# also catches trivial concatenated forms like "tellmeOTP".
_SENSITIVE_TOKEN_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in _SENSITIVE_KEYWORDS) + r")s?\b",
    re.IGNORECASE,
)

# 13–19 contiguous digits → card-like numbers per PRD §10.
_CARD_NUMBER_RE = re.compile(r"\b\d{13,19}\b")

# Common "share your X" prompt patterns. We keep the verb, replace the token.
_SHARE_PROMPT_RE = re.compile(
    r"\b(share|send|tell|give|provide|confirm)\s+"
    r"(?:me\s+|us\s+|your\s+|my\s+|the\s+)*"
    r"(otp|pin|password|code|secret|cvv|cvc)\b",
    re.IGNORECASE,
)

# Numeric amount-style codes (e.g. "OTP 1234") – redact the digits too.
_DIGIT_AFTER_SENSITIVE_RE = re.compile(
    r"\b(otp|pin|password|code|secret|cvv|cvc)\s*[:\-]?\s*\d+",
    re.IGNORECASE,
)

# Output length cap so summaries stay "two-second readable" per PRD §5.
_MAX_SUMMARY_LEN = 240

REDACTED = "[redacted]"
SENSITIVE = "[sensitive]"


def _redact_sensitive(text: str) -> str:
    """Replace sensitive tokens and numeric followers with placeholders."""
    out = text
    # First, redact digit-suffixed forms so "OTP 1234" becomes "[sensitive]".
    out = _DIGIT_AFTER_SENSITIVE_RE.sub(SENSITIVE, out)
    # Then, plain tokens.
    out = _SENSITIVE_TOKEN_RE.sub(SENSITIVE, out)
    # Then, "share your OTP" style prompts.
    out = _SHARE_PROMPT_RE.sub(SENSITIVE, out)
    # Finally, card-like numbers.
    out = _CARD_NUMBER_RE.sub(REDACTED, out)
    return out


def _collapse_sensitive_runs(text: str, placeholders: Iterable[str]) -> str:
    """Collapse repeated ``[sensitive]`` / ``[redacted]`` tokens into one.

    Handles separators like commas, ``and``, spaces, slashes, and pipes so
    the final summary is readable.
    """
    seen = list(placeholders)
    for token in seen:
        # Any run of 2+ placeholder tokens separated by common punctuation
        # or whitespace collapses to a single token.
        pattern = re.compile(
            r"(?:" + re.escape(token) + r")"
            r"(?:[\s,/|;]+(?:and\s+|or\s+)?"
            + re.escape(token)
            + r")+",
            re.IGNORECASE,
        )
        text = pattern.sub(token, text)
    return text


def sanitize(text: str) -> str:
    """Return a safety-cleaned agent summary.

    Steps:
        1. Strip card-like numeric sequences.
        2. Redact sensitive keyword tokens.
        3. Redact "share/send your OTP/PIN" prompt patterns.
        4. Collapse repeated placeholders.
        5. Cap to ``_MAX_SUMMARY_LEN`` characters.
    """
    if not text:
        return ""
    cleaned = _redact_sensitive(text)
    cleaned = _collapse_sensitive_runs(cleaned, [SENSITIVE, REDACTED])
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > _MAX_SUMMARY_LEN:
        cleaned = cleaned[: _MAX_SUMMARY_LEN - 1].rstrip() + "\u2026"
    return cleaned