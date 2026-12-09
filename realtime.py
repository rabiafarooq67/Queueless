"""Real-time updates over WebSocket.

Clients subscribe to a queue (/ws/queues/{id}) or to one token (/ws/tokens/{token}).
After every state change the routers call `manager.broadcast(queue_id)`, and each subscriber
receives a fresh snapshot with recalculated positions and waiting times.
"""
from collections import defaultdict
from typing import Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from . import services
from .database import db
from .errors import AppError

router = APIRouter(tags=["Real-time (WebSocket)"])


def _queue_event(queue_id: int) -> dict:
    with db() as conn:
        return {"event": "queue_update", "data": services.queue_status(conn, queue_id)}


def _token_event(token: str) -> dict:
    with db() as conn:
        return {"event": "token_update", "data": services.token_details(conn, token)}


class ConnectionManager:
    def __init__(self) -> None:
        # queue_id -> list of (websocket, token or None)
        self._subs: dict[int, list[tuple[WebSocket, Optional[str]]]] = defaultdict(list)

    async def connect(self, ws: WebSocket, queue_id: int, token: Optional[str] = None) -> None:
        await ws.accept()
        self._subs[queue_id].append((ws, token))

    def disconnect(self, ws: WebSocket, queue_id: int) -> None:
        self._subs[queue_id] = [s for s in self._subs[queue_id] if s[0] is not ws]

    async def broadcast(self, queue_id: int) -> None:
        subs = list(self._subs.get(queue_id, []))
        if not subs:
            return
        queue_payload = None
        for ws, token in subs:
            try:
                if token is None:
                    if queue_payload is None:
                        queue_payload = await run_in_threadpool(_queue_event, queue_id)
                    payload = queue_payload
                else:
                    payload = await run_in_threadpool(_token_event, token)
                await ws.send_json(payload)
            except Exception:           # dead connection or vanished data: drop it
                self.disconnect(ws, queue_id)

    async def broadcast_many(self, queue_ids: list[int]) -> None:
        for qid in sorted(set(queue_ids)):
            await self.broadcast(qid)


manager = ConnectionManager()


@router.websocket("/ws/queues/{queue_id}")
async def watch_queue(ws: WebSocket, queue_id: int):
    """Live feed of one queue: now serving, waiting list, positions and waiting times."""
    try:
        first = await run_in_threadpool(_queue_event, queue_id)
    except AppError:
        await ws.close(code=4404)
        return
    await manager.connect(ws, queue_id)
    await ws.send_json(first)
    try:
        while True:
            await ws.receive_text()      # we only push; incoming messages are ignored
    except WebSocketDisconnect:
        manager.disconnect(ws, queue_id)


@router.websocket("/ws/tokens/{token}")
async def watch_token(ws: WebSocket, token: str):
    """Live feed for one customer's token: status, position and estimated wait."""
    try:
        first = await run_in_threadpool(_token_event, token)
    except AppError:
        await ws.close(code=4404)
        return
    queue_id = first["data"]["queue_id"]
    await manager.connect(ws, queue_id, token)
    await ws.send_json(first)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(ws, queue_id)
