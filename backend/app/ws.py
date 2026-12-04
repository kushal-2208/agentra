"""WebSocket connection manager and live event broadcaster (Member 1)."""

import asyncio
import json
import logging
from typing import Any

from fastapi import WebSocket

from app import config

logger = logging.getLogger(__name__)


async def _safe_close(websocket: Any, code: int = 1001) -> None:
    """Close a WebSocket best-effort without letting timeouts or errors propagate."""
    close_fn = getattr(websocket, "close", None)
    if close_fn is None:
        return
    try:
        async with asyncio.timeout(1.0):
            try:
                await close_fn(code=code)
            except TypeError:
                await close_fn()
    except Exception as exc:
        logger.debug("WebSocket close ignored (%s)", type(exc).__name__)


class ConnectionManager:
    """Tracks active WebSocket clients and broadcasts JSON events safely."""

    def __init__(self) -> None:
        # Key by object id so test doubles without __hash__ still work safely.
        self._connections: dict[int, tuple[Any, asyncio.Lock]] = {}

    @property
    def active_count(self) -> int:
        """Return the number of currently tracked WebSocket clients."""
        return len(self._connections)

    async def connect(self, websocket: WebSocket) -> None:
        """Accept and register a WebSocket client."""
        await websocket.accept()
        self._connections[id(websocket)] = (websocket, asyncio.Lock())
        logger.info("WebSocket client connected (total=%d)", len(self._connections))

    def disconnect(self, websocket: Any) -> None:
        """Unregister a WebSocket client without raising if already removed."""
        removed = self._connections.pop(id(websocket), None)
        if removed is not None:
            logger.info("WebSocket client disconnected (total=%d)", len(self._connections))

    async def _send_text(
        self,
        conn_id: int,
        websocket: Any,
        lock: asyncio.Lock,
        payload: str,
    ) -> None:
        """Serialize writes per client and drop slow or broken sockets."""
        try:
            async with lock:
                if conn_id not in self._connections:
                    return
                async with asyncio.timeout(config.WS_SEND_TIMEOUT):
                    await websocket.send_text(payload)
        except TimeoutError:
            logger.warning(
                "WebSocket send timed out after %.1fs; disconnecting client",
                config.WS_SEND_TIMEOUT,
            )
            self.disconnect(websocket)
            await _safe_close(websocket, code=1001)
        except Exception as exc:
            logger.debug(
                "WebSocket send failed (%s); disconnecting client",
                type(exc).__name__,
            )
            self.disconnect(websocket)
            await _safe_close(websocket, code=1001)

    async def send_json(self, websocket: Any, event: dict[str, Any]) -> None:
        """Send one JSON event to a single connected client using its write lock."""
        entry = self._connections.get(id(websocket))
        if entry is None:
            return
        ws_obj, lock = entry
        await self._send_text(id(websocket), ws_obj, lock, json.dumps(event))

    async def broadcast(self, event: dict[str, Any]) -> None:
        """Broadcast a JSON event concurrently to all connected WebSocket clients."""
        if not self._connections:
            return
        payload = json.dumps(event)
        targets = list(self._connections.items())
        await asyncio.gather(
            *(
                self._send_text(conn_id, ws_obj, lock, payload)
                for conn_id, (ws_obj, lock) in targets
            ),
            return_exceptions=True,
        )

    async def _close_client(
        self,
        websocket: Any,
        lock: asyncio.Lock,
        code: int,
    ) -> None:
        """Wait briefly for any in-flight write, unregister, and close cleanly."""
        self.disconnect(websocket)
        try:
            async with asyncio.timeout(config.WS_SEND_TIMEOUT):
                async with lock:
                    await _safe_close(websocket, code=code)
        except Exception:
            await _safe_close(websocket, code=code)

    async def close_all(self, code: int = 1001) -> None:
        """Close all connected WebSocket clients cleanly on application shutdown."""
        if not self._connections:
            return
        targets = list(self._connections.values())
        logger.info("Closing %d WebSocket client(s) with code %d", len(targets), code)
        await asyncio.gather(
            *(self._close_client(ws_obj, lock, code) for ws_obj, lock in targets),
            return_exceptions=True,
        )


manager = ConnectionManager()


async def broadcast(event: dict[str, Any]) -> None:
    """Broadcast a JSON event through the shared WebSocket manager."""
    await manager.broadcast(event)
