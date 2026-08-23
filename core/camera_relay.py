import asyncio
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import WebSocket, WebSocketDisconnect


CameraRole = Literal["publisher", "viewer"]
ALLOWED_SIGNAL_TYPES = {"offer", "answer", "ice-candidate", "hangup", "camera-status"}


@dataclass
class CameraInvite:
    token: str
    room_id: str
    view: str
    created_by: str
    created_at: datetime
    expires_at: datetime
    publisher: WebSocket | None = None
    viewer: WebSocket | None = None
    pending_for_publisher: list[dict[str, Any]] = field(default_factory=list)
    pending_for_viewer: list[dict[str, Any]] = field(default_factory=list)

    @property
    def expired(self) -> bool:
        return datetime.now(timezone.utc) >= self.expires_at

    def public_status(self) -> dict[str, Any]:
        return {
            "room_id": self.room_id,
            "view": self.view,
            "expires_at": self.expires_at.isoformat(),
            "publisher_connected": self.publisher is not None,
            "viewer_connected": self.viewer is not None,
        }


class CameraRelayHub:
    """Single-process WebRTC signaling relay for the local hotspot prototype."""

    def __init__(self) -> None:
        self._invites: dict[str, CameraInvite] = {}
        self._lock = asyncio.Lock()

    async def create_invite(
        self,
        room_id: str,
        view: str,
        created_by: str,
        lifetime_minutes: int = 30,
    ) -> CameraInvite:
        now = datetime.now(timezone.utc)
        old_sockets: list[WebSocket] = []
        async with self._lock:
            self._prune_locked(now)
            for token, invite in list(self._invites.items()):
                if invite.room_id == room_id and invite.view == view:
                    if invite.publisher:
                        old_sockets.append(invite.publisher)
                    if invite.viewer:
                        old_sockets.append(invite.viewer)
                    del self._invites[token]

            invite = CameraInvite(
                token=secrets.token_urlsafe(32),
                room_id=room_id,
                view=view,
                created_by=created_by,
                created_at=now,
                expires_at=now + timedelta(minutes=lifetime_minutes),
            )
            self._invites[invite.token] = invite

        for websocket in old_sockets:
            await self._close_safely(websocket, 1008, "Camera link replaced")
        return invite

    async def get_invite(self, token: str) -> CameraInvite | None:
        async with self._lock:
            self._prune_locked(datetime.now(timezone.utc))
            return self._invites.get(token)

    async def room_status(self, room_id: str) -> list[dict[str, Any]]:
        async with self._lock:
            self._prune_locked(datetime.now(timezone.utc))
            return [
                invite.public_status()
                for invite in self._invites.values()
                if invite.room_id == room_id
            ]

    async def revoke(self, token: str) -> bool:
        sockets: list[WebSocket] = []
        async with self._lock:
            invite = self._invites.pop(token, None)
            if not invite:
                return False
            if invite.publisher:
                sockets.append(invite.publisher)
            if invite.viewer:
                sockets.append(invite.viewer)
        for websocket in sockets:
            await self._close_safely(websocket, 1008, "Camera link revoked")
        return True

    async def connect(self, token: str, role: CameraRole, websocket: WebSocket) -> bool:
        replaced: WebSocket | None = None
        peer: WebSocket | None = None
        pending: list[dict[str, Any]] = []
        async with self._lock:
            self._prune_locked(datetime.now(timezone.utc))
            invite = self._invites.get(token)
            if not invite:
                return False

            if role == "publisher":
                replaced = invite.publisher
                invite.publisher = websocket
                pending = invite.pending_for_publisher[:]
                invite.pending_for_publisher.clear()
                peer = invite.viewer
            else:
                replaced = invite.viewer
                invite.viewer = websocket
                pending = invite.pending_for_viewer[:]
                invite.pending_for_viewer.clear()
                peer = invite.publisher

        if replaced and replaced is not websocket:
            await self._close_safely(replaced, 1008, "New connection replaced this viewer")
        for message in pending:
            await self._send_safely(websocket, message)
        if peer:
            await self._send_safely(peer, {"type": "peer-status", "role": role, "connected": True})
        return True

    async def forward(
        self,
        token: str,
        sender_role: CameraRole,
        message: dict[str, Any],
    ) -> None:
        message_type = str(message.get("type") or "")
        if message_type not in ALLOWED_SIGNAL_TYPES:
            return

        forwarded = {**message, "from": sender_role}
        target: WebSocket | None = None
        async with self._lock:
            invite = self._invites.get(token)
            if not invite or invite.expired:
                return
            if sender_role == "publisher":
                target = invite.viewer
                if not target:
                    invite.pending_for_viewer.append(forwarded)
                    invite.pending_for_viewer = invite.pending_for_viewer[-100:]
            else:
                target = invite.publisher
                if not target:
                    invite.pending_for_publisher.append(forwarded)
                    invite.pending_for_publisher = invite.pending_for_publisher[-100:]

        if target:
            await self._send_safely(target, forwarded)

    async def disconnect(self, token: str, role: CameraRole, websocket: WebSocket) -> None:
        peer: WebSocket | None = None
        async with self._lock:
            invite = self._invites.get(token)
            if not invite:
                return
            if role == "publisher" and invite.publisher is websocket:
                invite.publisher = None
                peer = invite.viewer
            elif role == "viewer" and invite.viewer is websocket:
                invite.viewer = None
                peer = invite.publisher
        if peer:
            await self._send_safely(peer, {"type": "peer-status", "role": role, "connected": False})

    def _prune_locked(self, now: datetime) -> None:
        for token, invite in list(self._invites.items()):
            if now >= invite.expires_at:
                del self._invites[token]

    @staticmethod
    async def _send_safely(websocket: WebSocket, message: dict[str, Any]) -> None:
        try:
            await websocket.send_json(message)
        except (RuntimeError, WebSocketDisconnect):
            pass

    @staticmethod
    async def _close_safely(websocket: WebSocket, code: int, reason: str) -> None:
        try:
            await websocket.close(code=code, reason=reason)
        except (RuntimeError, WebSocketDisconnect):
            pass


camera_relay_hub = CameraRelayHub()
