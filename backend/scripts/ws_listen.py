"""Standalone WebSocket listener script for watching live Agentra events."""

import asyncio
import json
import os
import sys
from datetime import datetime
from typing import Any

import websockets
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI


def _local_time() -> str:
    """Return the current local clock time formatted for console log lines."""
    return datetime.now().strftime("%H:%M:%S")


async def _send_pings(websocket: Any) -> None:
    """Send a text ping every 20 seconds so the server responds with pong."""
    while True:
        await asyncio.sleep(20)
        await websocket.send("ping")


async def listen(url: str) -> int:
    """Connect to Agentra /ws and print each event on one line until closed."""
    try:
        async with websockets.connect(url, ping_interval=None) as websocket:
            print(f"[{_local_time()}] Connected to {url} (Ctrl+C to stop)", flush=True)
            ping_task = asyncio.create_task(_send_pings(websocket))
            try:
                async for message in websocket:
                    if isinstance(message, bytes):
                        formatted = repr(message)
                    else:
                        try:
                            formatted = json.dumps(json.loads(message))
                        except ValueError:
                            formatted = message
                    print(f"[{_local_time()}] {formatted}", flush=True)
            finally:
                ping_task.cancel()
                await asyncio.gather(ping_task, return_exceptions=True)
        close_code = getattr(websocket, "close_code", None)
        suffix = f" (code={close_code})" if close_code is not None else ""
        print(f"[{_local_time()}] Connection closed cleanly{suffix}.", flush=True)
        return 0
    except ConnectionClosed as exc:
        code = exc.rcvd.code if exc.rcvd is not None else "unknown"
        reason = exc.rcvd.reason if exc.rcvd is not None and exc.rcvd.reason else ""
        detail = f" ({reason})" if reason else ""
        print(
            f"[{_local_time()}] Connection closed by server (code={code}{detail}).",
            flush=True,
        )
        return 0
    except (OSError, InvalidHandshake, InvalidURI, TimeoutError) as exc:
        print(
            f"Could not connect to Agentra WebSocket at {url}. "
            f"Is uvicorn running? ({exc})",
            file=sys.stderr,
            flush=True,
        )
        return 1
    except asyncio.CancelledError:
        return 0


def main() -> int:
    """Run the WebSocket listener until server disconnect or Ctrl+C."""
    url = os.getenv("MONITOR_WS_URL", "ws://127.0.0.1:8000/ws")
    try:
        return asyncio.run(listen(url))
    except KeyboardInterrupt:
        print(f"\n[{_local_time()}] Listener stopped.", flush=True)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
