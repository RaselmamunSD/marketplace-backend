import secrets
import time
from collections import defaultdict
from typing import Any

from fastapi import WebSocket


class WsTicketStore:
    """Single-use, short-lived WebSocket connection tickets (60s TTL).

    Prevents long-lived JWTs from appearing in WS query strings or proxy logs.
    Multi-replica deployments swap this store for Redis `SETEX` + `GETDEL`.
    """

    def __init__(self, ttl_seconds: int = 60) -> None:
        self.ttl_seconds = ttl_seconds
        self._tickets: dict[str, tuple[str, float]] = {}

    def issue(self, user_id: str) -> str:
        self._prune()
        ticket = secrets.token_urlsafe(32)
        self._tickets[ticket] = (user_id, time.monotonic() + self.ttl_seconds)
        return ticket

    def consume(self, ticket: str) -> str | None:
        self._prune()
        entry = self._tickets.pop(ticket, None)
        if entry is None:
            return None
        user_id, expires_at = entry
        if expires_at < time.monotonic():
            return None
        return user_id

    def _prune(self) -> None:
        now = time.monotonic()
        expired = [k for k, (_, exp) in self._tickets.items() if exp < now]
        for k in expired:
            self._tickets.pop(k, None)

    def clear(self) -> None:
        self._tickets.clear()


class ConnectionManager:
    """Manages active WebSocket connections keyed by user_id."""

    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)

    async def connect(self, user_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self._connections[user_id].add(ws)

    def disconnect(self, user_id: str, ws: WebSocket) -> None:
        conns = self._connections.get(user_id)
        if conns:
            conns.discard(ws)
            if not conns:
                self._connections.pop(user_id, None)

    def is_online(self, user_id: str) -> bool:
        return bool(self._connections.get(user_id))

    async def send_to_user(self, user_id: str, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(self._connections.get(user_id, ())):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(user_id, ws)

    async def broadcast_to_users(self, user_ids: list[str], payload: dict[str, Any]) -> None:
        for uid in set(user_ids):
            await self.send_to_user(uid, payload)


ticket_store = WsTicketStore(ttl_seconds=60)
ws_manager = ConnectionManager()
