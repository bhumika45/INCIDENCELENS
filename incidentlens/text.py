"""Text helpers: variable masking for grouping, PII/secret redaction for the LLM,
and exception / stack-frame extraction."""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Optional

# Order matters: specific patterns first, plain numbers last.
_MASKS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "<UUID>"),
    (re.compile(r"https?://([^/\s:'\"]+)[^\s'\"]*"), r"<URL:\1>"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<EMAIL>"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"), "<IP>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b|\b(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{12,}\b"), "<HEX>"),
    (re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?"), "<NUM>"),
]


def mask(text: str) -> str:
    """Replace variable parts (ids, numbers, emails, URLs...) with placeholders."""
    for pattern, repl in _MASKS:
        text = pattern.sub(repl, text)
    return text


_REDACTIONS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 <REDACTED>"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?key|token|authorization)"
                r"(\s*[=:]\s*)([^\s,;&\"']+)"), r"\1\2<REDACTED>"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<EMAIL>"),
    (re.compile(r"\b(?:\d[ -]?){12,18}\d\b"), "<REDACTED_NUMBER>"),
    (re.compile(r"(?<![\d\w])(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)"), "<PHONE>"),
]


def redact(text: str) -> str:
    """Remove secrets and personal data before text is sent to an LLM."""
    for pattern, repl in _REDACTIONS:
        text = pattern.sub(repl, text)
    return text


JAVA_EXC = re.compile(r"\b((?:[a-zA-Z_][\w$]*\.)+[A-Z][\w$]*(?:Exception|Error))\b")
JAVA_FRAME = re.compile(r"^\s*at\s+([\w$.<>/]+)\(")
PY_FRAME = re.compile(r'^\s*File "([^"]+)", line \d+, in ([\w<>]+)')
PY_EXC_LINE = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Timeout|Exit|Interrupt))(?::|$)")
JAVA_LIB_PREFIXES = (
    "java.", "javax.", "jdk.", "sun.", "org.springframework.", "org.apache.", "com.zaxxer.",
    "io.netty.", "reactor.", "kotlin.", "com.fasterxml.",
)


def exception_and_frame(message: str, stack: str) -> tuple[Optional[str], Optional[str]]:
    """Return (exception type, top application frame) from a message + stack trace."""
    lines = stack.splitlines() if stack else []

    py_frames = [m for m in (PY_FRAME.match(l) for l in lines) if m]
    if py_frames:
        exc = None
        for l in reversed(lines):
            m = PY_EXC_LINE.match(l.strip())
            if m:
                exc = m.group(1)
                break
        app = [f for f in py_frames if "site-packages" not in f.group(1)
               and "/lib/python" not in f.group(1)]
        f = (app or py_frames)[-1]  # innermost application frame
        return exc, f"{PurePosixPath(f.group(1)).name}:{f.group(2)}"

    m = JAVA_EXC.search(stack or "") or JAVA_EXC.search(message or "")
    exc = m.group(1) if m else None
    frames = [m.group(1) for m in (JAVA_FRAME.match(l) for l in lines) if m]
    app = [f for f in frames if not f.startswith(JAVA_LIB_PREFIXES)]
    frame = (app or frames)[0] if frames else None
    return exc, frame


def truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."
