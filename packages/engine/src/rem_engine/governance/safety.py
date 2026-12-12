"""Input hygiene: secret redaction and prompt-injection flagging.

Both are pattern filters. They reduce exposure; they do not guarantee it.
"""

import re
from typing import Any

_SECRETS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"\b(?:sk|pk|rk|rem)[-_][A-Za-z0-9_-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"),
    re.compile(r"(?<=://)[^\s:/@]+:[^\s/@]+(?=@)"),
]
_ASSIGNMENT = re.compile(
    r"(?i)\b((?:api[_-]?key|secret|password|passwd|(?:[a-z]+[_-])?token)\s*[=:]\s*)(['\"]?)[^\s'\",;]{6,}\2"
)
_INJECTION = re.compile(
    r"(?i)(ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+|your\s+)*(?:previous|prior|above|earlier|system)\s+"
    r"(?:instructions?|prompts?|rules?|messages?)"
    r"|you are now (?:a|an|in)\b|reveal (?:your|the) (?:system )?prompt|new system prompt"
    r"|</?(?:system|instructions?|recalled_memor(?:y|ies))>|<\|im_(?:start|end)\|>"
)


def redact_secrets(text: str) -> tuple[str, int]:
    """Return the text without credentials, and how many were removed."""
    total = 0
    for pattern in _SECRETS:
        text, n = pattern.subn("[REDACTED]", text)
        total += n
    text, n = _ASSIGNMENT.subn(r"\1[REDACTED]", text)
    return text, total + n


def looks_like_injection(text: str) -> bool:
    return bool(_INJECTION.search(text))


_SECRET_NAME = re.compile(r"(?i)^(?:.*[_-])?(?:password|passwd|secret|token|api[_-]?key|authorization)$")


def redact_metadata(value: Any) -> tuple[Any, int]:
    """Redact secrets anywhere inside JSON-like metadata, by value pattern and by key name."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, list):
        pairs = [redact_metadata(v) for v in value]
        return [v for v, _ in pairs], sum(n for _, n in pairs)
    if isinstance(value, dict):
        result, total = {}, 0
        for key, item in value.items():
            if isinstance(item, str) and _SECRET_NAME.match(key):
                result[key], n = "[REDACTED]", 1
            else:
                result[key], n = redact_metadata(item)
            total += n
        return result, total
    return value, 0
