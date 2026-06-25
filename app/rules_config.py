"""Static rule definitions for the QueueStorm ticket classifier.

Centralizes:

* Case-type regex patterns in **priority order** (first match wins, per PRD §8.1).
* Bengali keyword equivalents, merged into the same regexes.
* Severity default + critical-boost keyword sets.
* Department routing table.
* Helper for severity escalation.

Keeping these in one module makes the engine easy to tune and audit.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Locale keyword sets (PRD §8.1: bn + mixed support)
# ---------------------------------------------------------------------------

# Bengali keywords per case_type. Each list is OR-joined into the case rule.
BN_WRONG_TRANSFER = [r"\bভুল\b", r"\bভুল\s*(?:নম্বর|নাম্বার|পাঠানো|প্রাপক)\b"]
BN_PAYMENT_FAILED = [r"(?:পেমেন্ট|লেনদেন).*(?:ব্যর্থ|কেটে\s*নেওয়া|সম্পন্ন\s*হয়নি)"]
BN_REFUND_REQUEST = [r"\bরিফান্ড\b", r"\bটাকা\s*ফেরত\b", r"পেমেন্ট\s*বাতিল"]
BN_PHISHING = [r"\bওটিপি\b", r"\bপিন\b", r"\bপাসওয়ার্ড\b", r"পুরস্কার\s*দাবি"]

# English keyword fragments per case_type.
EN_WRONG_TRANSFER = [
    r"\bwrong\s+(?:number|transfer|recipient)\b",
    r"\bsent\s+to\s+the\s+wrong\b",
    r"\bsent\s+to\s+a\s+wrong\b",
    r"\bmisrouted\b",
    r"\baccidentally\s+sent\b",
    r"\bsent\s+(?:it|them|money)\s+to\s+the\s+wrong\b",
]
EN_PAYMENT_FAILED = [
    r"\bpayment\s+(?:failed|was\s+failed|not\s+successful|unsuccessful)\b",
    r"\btransaction\s+(?:failed|not\s+successful|unsuccessful)\b",
    r"\bbalance\s+(?:was\s+)?deducted\b",
    r"\bdeducted\s+but\b",
    r"\bamount\s+(?:was\s+)?deducted\b",
    r"\bcharged\s+but\b",
]
EN_REFUND_REQUEST = [
    r"\brefund\b",
    r"\bmoney\s+back\b",
    r"\bcancel\s+(?:my\s+)?(?:payment|order|transaction)\b",
    r"\breturn\s+(?:my\s+)?money\b",
    r"\breverse\s+(?:my\s+)?(?:payment|transaction)\b",
]
EN_PHISHING = [
    r"\botp\b",
    r"\bpin\b",
    r"\bpassword\b",
    r"\bsecret\s+code\b",
    r"\bverify\s+(?:your|my)\b",
    r"\bcall(?:ing)?\s+from\s+bkash\b",
    r"\bclaim\s+(?:your|my)\s+prize\b",
    r"\burgent(?:ly)?\s+verify\b",
    r"\bsend\s+(?:me\s+)?(?:your|my)\s+otp\b",
    r"\bsend\s+(?:me\s+)?(?:your|my)\s+pin\b",
]

# ---------------------------------------------------------------------------
# Amount extraction (PRD §8.4)
# ---------------------------------------------------------------------------

# "5000 taka", "5000 টাকা", "BDT 5000", "৳5000"
AMOUNT_TAKA_PATTERN = rf"(\d{{1,9}})\s*(?:taka|টাকা)"
AMOUNT_BDT_PATTERN = rf"(?:bdt|৳)\s*(\d{{1,9}})"
AMOUNT_TAKA_RE = re.compile(AMOUNT_TAKA_PATTERN, re.IGNORECASE | re.UNICODE)
AMOUNT_BDT_RE = re.compile(AMOUNT_BDT_PATTERN, re.IGNORECASE | re.UNICODE)

# ---------------------------------------------------------------------------
# Severity boost keywords (PRD §8.2)
# ---------------------------------------------------------------------------

# Generic boost: explicit "urgent", "critical", or large-amount phrases.
SEVERITY_BOOST_PATTERN = (
    r"\b(?:urgent(?:ly)?|critical|asap|emergency|immediately|right\s+now)\b"
    r"|\b(?:large\s+amount|all\s+my\s+money|salary|fraud|scam|unauthorised|"
    r"unauthorized|payment\s+deadline|money\s+stuck)\b"
)
SEVERITY_BOOST_RE = re.compile(SEVERITY_BOOST_PATTERN, re.IGNORECASE | re.UNICODE)

# Bengali equivalents for severity boost (boost only, not detection).
SEVERITY_BOOST_BN_PATTERN = (
    r"(?:জরুরি|সঙ্কট|এখনই|ঠকা|বেতন|সম্পূর্ণ\s*টাকা)"
)
SEVERITY_BOOST_BN_RE = re.compile(SEVERITY_BOOST_BN_PATTERN, re.UNICODE)

# Numeric threshold for critical severity (PRD §8.2: > 50,000 BDT).
CRITICAL_AMOUNT_THRESHOLD_BDT = 50000

# ---------------------------------------------------------------------------
# Severity ladder
# ---------------------------------------------------------------------------

SEVERITY_ORDER = ["low", "medium", "high", "critical"]


def bump_severity(current: str, target: str) -> str:
    """Return the higher of ``current`` and ``target``."""
    cur = SEVERITY_ORDER.index(current) if current in SEVERITY_ORDER else 0
    tgt = SEVERITY_ORDER.index(target) if target in SEVERITY_ORDER else 0
    return SEVERITY_ORDER[max(cur, tgt)]


# ---------------------------------------------------------------------------
# Department routing table (PRD §8.3)
# ---------------------------------------------------------------------------

CASE_TYPE_TO_DEPARTMENT: Dict[str, str] = {
    "wrong_transfer": "dispute_resolution",
    "payment_failed": "payments_ops",
    "refund_request": "customer_support",
    "phishing_or_social_engineering": "fraud_risk",
    "other": "customer_support",
}

# ---------------------------------------------------------------------------
# Case-type rule builder
# ---------------------------------------------------------------------------

_CASE_TYPE_DEFAULTS = {
    "wrong_transfer": "high",
    "payment_failed": "high",
    "refund_request": "low",
    "phishing_or_social_engineering": "critical",
    "other": "low",
}


def _build_case_pattern(en_list: List[str], bn_list: List[str]) -> re.Pattern:
    """Combine EN + BN keyword fragments into a single compiled regex.

    Uses case-insensitive matching; Bengali blocks are matched verbatim
    (no flag needed since Bengali is in the BMP-ish Unicode block).
    """
    fragments = en_list + bn_list
    if not fragments:
        return re.compile(r"(?!)")  # never matches
    body = "(?:" + "|".join(fragments) + ")"
    return re.compile(body, re.IGNORECASE | re.UNICODE)


@dataclass(frozen=True)
class CompiledRules:
    """All compiled regex objects ready for runtime use."""

    case_rules: List[Tuple[str, re.Pattern, str]] = field(default_factory=list)
    amount_taka: re.Pattern = AMOUNT_TAKA_RE
    amount_bdt: re.Pattern = AMOUNT_BDT_RE
    severity_boost: re.Pattern = SEVERITY_BOOST_RE
    severity_boost_bn: re.Pattern = SEVERITY_BOOST_BN_RE


def _build_rules() -> CompiledRules:
    """Construct compiled rules in PRD-mandated priority order."""
    ordered = [
        ("wrong_transfer", _build_case_pattern(EN_WRONG_TRANSFER, BN_WRONG_TRANSFER)),
        ("payment_failed", _build_case_pattern(EN_PAYMENT_FAILED, BN_PAYMENT_FAILED)),
        ("refund_request", _build_case_pattern(EN_REFUND_REQUEST, BN_REFUND_REQUEST)),
        (
            "phishing_or_social_engineering",
            _build_case_pattern(EN_PHISHING, BN_PHISHING),
        ),
    ]
    rules: List[Tuple[str, re.Pattern, str]] = []
    for case_type, pattern in ordered:
        rules.append((case_type, pattern, _CASE_TYPE_DEFAULTS[case_type]))
    return CompiledRules(case_rules=rules)


RULES: CompiledRules = _build_rules()


# Convenience: expose pattern strings for tests / debugging.
__all__ = [
    "CASE_TYPE_TO_DEPARTMENT",
    "CRITICAL_AMOUNT_THRESHOLD_BDT",
    "RULES",
    "SEVERITY_ORDER",
    "bump_severity",
    "extract_amount_patterns",
]


def extract_amount_patterns() -> Tuple[re.Pattern, re.Pattern]:
    """Return (taka, bdt) compiled patterns for downstream callers."""
    return AMOUNT_TAKA_RE, AMOUNT_BDT_RE


# Silence "unused import" for Optional/Tuple in some linters — they are exported.
_ = Optional
_ = Tuple