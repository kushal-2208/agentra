"""Send a one-off test message via the Telegram notifier without printing secrets."""

import sys
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent
load_dotenv(dotenv_path=ROOT_DIR / ".env")

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

TEST_MESSAGE = "Agentra test message"


def main() -> int:
    """Send a plain-text test alert and print only 'Sent' or a short failure reason."""
    from app import notifier

    error_reason = notifier._send_telegram_message(TEST_MESSAGE)
    if error_reason is None:
        print("Sent")
        return 0

    print(f"Failed: {error_reason}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
