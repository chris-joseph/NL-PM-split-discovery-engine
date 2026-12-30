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

# @name, also when other text runs straight into it. Not "@1000 subscribers" or "@0x7642".
HANDLE_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])@(?!\d+(?![A-Za-z0-9_-])|0x[0-9a-fA-F])"
    r"(?:[A-Za-z0-9_](?:[A-Za-z0-9_.-]*[A-Za-z0-9_])"
    r"|[^\x00-\x7F\s“”‘’…—–][^\s@,;:!?\"'()\[\]{}<>]+)"
)

# Other places a person is named: Reddit and Lemmy users, LinkedIn profiles, and values pasted in server logs.
PROFILE_LINK_RE = re.compile(r"\[[^\]\n]{1,60}\]\((https?://[^)\s]+/(?:u|user)/)[^)\s]+\)")
USER_RE = re.compile(r"(?i)((?<![\w./])u/|/u/|reddit\.com/user/)[A-Za-z0-9_-]{2,}")
LINKEDIN_RE = re.compile(r"(?i)(linkedin\.com/in/)[A-Za-z0-9_%-]+")
_IP = r"(?:\d{1,3}\.){3}(?:\d{1,3}|X\b)"
IP_AFTER_RE = re.compile(rf"(?i)((?:remoteAddr[\\\"': ]+|Remote Address[:* ]+|\bfrom ))({_IP})")
IP_LOG_RE = re.compile(rf"{_IP}(?= - - \[|,\d{{1,2}}/[A-Z][a-z]{{2}}/\d{{4}})")
SECRET_RE = re.compile(r"(?i)((?:password|passwd|secret)\w*[\"']?\s*[=:]\s*[\"']?)(?![\[<$\s\"'])[^\s\"'&]{6,}")
TOKEN_RE = re.compile(r"eyJ[A-Za-z0-9_-]{15,}(?:\.[A-Za-z0-9_-]+){1,2}")


def redact_pii(text: str) -> tuple[str, dict[str, int]]:
    """Redact emails, UPI IDs, phone numbers, user names, IP addresses and pasted secrets from free text.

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
    out = PROFILE_LINK_RE.sub(r"[[HANDLE]](\1[HANDLE])", out)
    out = USER_RE.sub(r"\1[HANDLE]", out)
    out = LINKEDIN_RE.sub(r"\1[HANDLE]", out)
    out = IP_AFTER_RE.sub(r"\1[IP]", out)
    out = IP_LOG_RE.sub("[IP]", out)
    out = SECRET_RE.sub(r"\1[SECRET]", out)
    out = TOKEN_RE.sub("[SECRET]", out)
    return out, counts
