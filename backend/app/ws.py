"""WebSocket connection manager and live event broadcaster (Member 1)."""

from typing import Any
from fastapi import WebSocket


class ConnectionManager:
    """Manages active dashboard WebSocket connections (real WS added in Phase 5)."""

    async def connect(self, websocket: WebSocket) -> None:
        """Accept and track a new WebSocket client."""
        raise NotImplementedError("WebSocket endpoint is implemented in Phase 5.")

    def disconnect(self, websocket: WebSocket) -> None:
        """Remove a disconnected WebSocket client."""
        raise NotImplementedError("WebSocket endpoint is implemented in Phase 5.")

    async def broadcast(self, event: dict[str, Any]) -> None:
        """Send a JSON event to all connected WebSocket clients (safe no-op in Phase 2)."""
        return None


manager = ConnectionManager()


async def broadcast(event: dict[str, Any]) -> None:
    """Broadcast a JSON event through the shared WebSocket manager (safe no-op in Phase 2)."""
    await manager.broadcast(event)
