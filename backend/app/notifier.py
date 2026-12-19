"""Telegram Bot API alert notifier (Member 2)."""

import logging

import requests

from app import config

logger = logging.getLogger("agentra.notifier")

TELEGRAM_API_BASE = "https://api.telegram.org"
MESSAGE_PREFIX = "Agentra alert:\n"
MAX_MESSAGE_LENGTH = 4096
REQUEST_TIMEOUT = 5
_NOT_CONFIGURED = "TELEGRAM_TOKEN or TELEGRAM_CHAT_ID is empty"


def _format_message(text: str) -> str:
    """Prefix the alert text and truncate it to Telegram's 4096-character limit."""
    body = "" if text is None else str(text)
    message = f"{MESSAGE_PREFIX}{body}"
    if len(message) > MAX_MESSAGE_LENGTH:
        return message[: MAX_MESSAGE_LENGTH - 3] + "..."
    return message


def _send_telegram_message(text: str) -> str | None:
    """Send a Telegram message and return None on success or a short safe failure reason."""
    token = (config.TELEGRAM_TOKEN or "").strip()
    chat_id = (config.TELEGRAM_CHAT_ID or "").strip()
    if not token or not chat_id:
        return _NOT_CONFIGURED

    url = f"{TELEGRAM_API_BASE}/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": _format_message(text),
    }

    try:
        response = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT)
    except requests.exceptions.Timeout:
        return "request timed out"
    except requests.exceptions.ConnectionError:
        return "connection error"
    except requests.exceptions.RequestException as exc:
        return f"request error ({type(exc).__name__})"
    except Exception as exc:  # noqa: BLE001 - notifier must never raise
        return f"unexpected error ({type(exc).__name__})"

    try:
        status_code = response.status_code
        if status_code != 200:
            return f"HTTP {status_code}"
        data = response.json()
    except Exception:  # noqa: BLE001 - handle any malformed response safely
        return "invalid response"

    if not isinstance(data, dict) or data.get("ok") is not True:
        return "Telegram API rejected the message"

    return None


def send_telegram_alert(text: str) -> None:
    """Send a plain-text Telegram alert via Bot API without ever raising an exception.

    Silently returns when TELEGRAM_TOKEN or TELEGRAM_CHAT_ID is empty.
    Designed to run inside asyncio.to_thread() after DB commits.
    """
    try:
        error_reason = _send_telegram_message(text)
        if error_reason is not None and error_reason != _NOT_CONFIGURED:
            logger.warning("Telegram alert failed: %s", error_reason)
    except Exception as exc:  # noqa: BLE001 - final safety net so alerts never break status updates
        logger.warning("Telegram alert failed: unexpected error (%s)", type(exc).__name__)
