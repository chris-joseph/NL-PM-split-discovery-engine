"""Remove personal identifiers from collected text."""

from __future__ import annotations

import re

# Order matters: emails -> UPI IDs -> phone numbers -> @handles
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

UPI_HANDLES = (
    r"okaxis|okhdfcbank|okicici|oksbi|okbizaxis|ybl|ibl|axl|paytm|ptyes|ptaxis|"
    r"pthdfc|ptsbi|upi|apl|abfspay|fbl|icici|sbi|hdfcbank|axisbank|kotak|barodampay|"
    r"indus|federal|jupiteraxis|sliceaxis|postbank|airtel|jio|freecharge|mobikwik|waicici|wahdfcbank|wasbi"
)

UPI_RE = re.compile(
    rf"\b[A-Za-z0-9][A-Za-z0-9._-]{{1,63}}@(?:{UPI_HANDLES}|ok[a-z]+)\b",
    re.IGNORECASE,
)

# Matches international phones (+91 98765 43210, +1-555-234-5678) and 10-digit Indian mobile numbers
PHONE_INTL_RE = re.compile(
    r"(?<![\w.])(?:\+91[\s\-]?|0?)(?:[6-9]\d{4}[\s\-]?\d{5}|[6-9]\d{2}[\s\-]\d{3}[\s\-]\d{4})\b"
    r"|(?<![\w.])\+\d{1,3}[\s\-]?\(?\d{2,4}\)?[\s\-]?\d{3,4}[\s\-]?\d{3,4}\b"
)

HANDLE_RE = re.compile(r"(?<![A-Za-z0-9._%+-])@[A-Za-z][A-Za-z0-9_.-]{1,30}\b")


def redact_pii(text: str) -> tuple[str, dict[str, int]]:
    """Redact emails, UPI IDs, phone numbers, and @handles from free text.

    Returns ``(redacted_text, counts_by_type)``.
    """
    counts = {"email": 0, "upi_id": 0, "phone": 0, "handle": 0}
    if not text:
        return "", counts

    def _sub(pattern: re.Pattern[str], label: str, s: str) -> str:
        s, n = pattern.subn(f"[{label}]", s)
        counts[label.lower()] += n
        return s

    out = text
    out = _sub(EMAIL_RE, "EMAIL", out)
    out = _sub(UPI_RE, "UPI_ID", out)
    out = _sub(PHONE_INTL_RE, "PHONE", out)
    out = _sub(HANDLE_RE, "HANDLE", out)
    return out, counts
