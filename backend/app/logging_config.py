"""Centralized logging setup with automatic secret redaction across logs and tracebacks."""

import logging
import os
import re
from collections.abc import Iterable

_DEFAULT_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"

# Keep scheme, user, and host intact while masking URL passwords.
_URL_PASSWORD_RE = re.compile(
    r"([a-zA-Z][a-zA-Z0-9+.-]*://[^\s:/@\"']+:)([^\s@/\"']+)(@)"
)

# Mask Telegram bot tokens appearing after "/bot" in HTTP(S) URLs.
_TELEGRAM_BOT_TOKEN_RE = re.compile(
    r"(https?://[^\s\"']+/bot)([^/\s?\"']+)"
)

# Mask HTTP Bearer authentication tokens.
_BEARER_TOKEN_RE = re.compile(
    r"\b(Bearer\s+)([^\s,;\"')]+)",
    re.IGNORECASE,
)

# Mask quoted JSON/dict/assignment values for common secret field names.
_QUOTED_SECRET_RE = re.compile(
    r"""(["']?(?:api_key|apikey|token|password|secret)["']?\s*[:=]\s*)(["'])((?:\\.|(?!\2).)*)\2""",
    re.IGNORECASE,
)

# Mask unquoted query parameter or key=value secrets.
_UNQUOTED_SECRET_RE = re.compile(
    r"""(\b(?:api_key|apikey|token|password|secret)\b\s*[:=]\s*)([^"'\s,&;}\])]+)""",
    re.IGNORECASE,
)

_TARGET_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


def redact_secrets(text: str) -> str:
    """Replace passwords, Telegram bot tokens, Bearer tokens, and secret keys with ***."""
    if not text:
        return text
    redacted = _URL_PASSWORD_RE.sub(r"\1***\3", text)
    redacted = _TELEGRAM_BOT_TOKEN_RE.sub(r"\1***", redacted)
    redacted = _BEARER_TOKEN_RE.sub(r"\1***", redacted)
    redacted = _QUOTED_SECRET_RE.sub(r"\1\2***\2", redacted)
    redacted = _UNQUOTED_SECRET_RE.sub(r"\1***", redacted)
    return redacted


class RedactingFormatter(logging.Formatter):
    """Logging formatter that scrubs secrets from the full formatted text and tracebacks."""

    def __init__(self, fmt: str = _DEFAULT_FORMAT) -> None:
        super().__init__(fmt=fmt)

    def format(self, record: logging.LogRecord) -> str:
        """Format the log record (including traceback) and redact sensitive values."""
        formatted = super().format(record)
        return redact_secrets(formatted)


def _resolve_log_level(level_name: str | None) -> int:
    """Parse LOG_LEVEL name cleanly, defaulting to INFO."""
    raw = (level_name if level_name is not None else os.getenv("LOG_LEVEL", "INFO")).strip().upper()
    if not raw:
        return logging.INFO
    numeric = logging.getLevelName(raw)
    if isinstance(numeric, int):
        return numeric
    return logging.INFO


def _apply_formatter(handlers: Iterable[logging.Handler], formatter: logging.Formatter) -> None:
    """Attach the redacting formatter to every handler in an iterable."""
    for handler in handlers:
        handler.setFormatter(formatter)


def setup_logging(level_name: str | None = None) -> int:
    """Configure root and Uvicorn loggers with secret redaction and return active level."""
    level = _resolve_log_level(level_name)
    formatter = RedactingFormatter()

    root = logging.getLogger()
    root.setLevel(level)
    if not root.handlers:
        root.addHandler(logging.StreamHandler())
    _apply_formatter(root.handlers, formatter)

    for logger_name in _TARGET_LOGGERS:
        uv_logger = logging.getLogger(logger_name)
        _apply_formatter(uv_logger.handlers, formatter)

    return level
