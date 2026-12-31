"""Log and error-message redaction utilities."""

from __future__ import annotations

import re
from typing import Iterable

_KV_SECRET_RE = re.compile(
    r"((?:cookie|token|sess_tk|sessdata|usrid|userid|password|passwd|secret|ticket|phpsessid|api[_-]?key)\s*[=:]\s*)([^\s;&\"'<>]+)",
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r"(Bearer\s+)([A-Za-z0-9._~+/=-]+)", re.IGNORECASE)
_HOME_PATH_RE = re.compile(r"(?:/home/[A-Za-z0-9._-]+|/Users/[A-Za-z0-9._-]+)(?:/[^\s\"']*)?")
_PRIVATE_IP_RE = re.compile(
    r"\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])(?:\.\d{1,3}){2})\b"
)


def redact_secrets(text: str, extra_values: Iterable[str] = ()) -> str:
    """Mask credentials, bearer tokens, private IPs, and user home paths."""
    out = str(text)
    out = _KV_SECRET_RE.sub(lambda m: f"{m.group(1)}<redacted len={len(m.group(2))}>", out)
    out = _BEARER_RE.sub(lambda m: f"{m.group(1)}<redacted len={len(m.group(2))}>", out)
    out = _PRIVATE_IP_RE.sub(lambda m: f"<redacted-ip len={len(m.group(0))}>", out)
    out = _HOME_PATH_RE.sub("<redacted-path>", out)
    for val in extra_values:
        if val and len(val) >= 4:
            out = out.replace(val, f"<redacted len={len(val)}>")
    return out
