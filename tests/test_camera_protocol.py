import unittest
from datetime import datetime, timedelta, timezone
from typing import Any

from core.camera_relay import CameraRelayHub
from core.classroom_matrix import ClassroomMatrixTracker
from routes.admin_routes import router as admin_router
from routes.camera_routes import router as camera_router


class FakeWebSocket:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.closed: tuple[int, str] | None = None

    async def send_json(self, message: dict[str, Any]) -> None:
        self.messages.append(message)

    async def close(self, code: int, reason: str) -> None:
        self.closed = (code, reason)


class CameraProtocolTest(unittest.IsolatedAsyncioTestCase):
    def test_matrix_requires_stable_crossing_before_in_out_event(self) -> None:
        tracker = ClassroomMatrixTracker(cooldown_seconds=10)
        now = datetime(2026, 8, 23, 8, 0, tzinfo=timezone.utc)

        def observe(y: float, seconds: int) -> dict[str, Any]:
            return tracker.observe(
                room_id="first-year-ai-ds-b2",
                view="front",
                student_id="STU-001",
                student_name="Navdeep",
                x=0.5,
                y=y,
                in_direction="bottom_to_top",
                observed_at=now + timedelta(seconds=seconds),
            )

        self.assertIsNone(observe(0.82, 0)["movement"])
        self.assertIsNone(observe(0.80, 1)["movement"])
        self.assertIsNone(observe(0.22, 2)["movement"])
        entered = observe(0.20, 3)
        self.assertEqual(entered["movement"], "in")
        self.assertEqual(entered["presence"], "in")

        self.assertIsNone(observe(0.82, 20)["movement"])
        exited = observe(0.84, 21)
        self.assertEqual(exited["movement"], "out")
        self.assertEqual(exited["presence"], "out")

    async def test_invite_and_bidirectional_signaling(self) -> None:
        hub = CameraRelayHub()
        invite = await hub.create_invite(
            room_id="first-year-ai-ds-b1",
            view="front",
            created_by="TEST-ADMIN",
        )
        viewer = FakeWebSocket()
        phone = FakeWebSocket()

        self.assertTrue(await hub.connect(invite.token, "viewer", viewer))
        self.assertTrue(await hub.connect(invite.token, "publisher", phone))
        self.assertEqual(viewer.messages[-1]["type"], "peer-status")

        await hub.forward(
            invite.token,
            "publisher",
            {"type": "offer", "description": {"type": "offer", "sdp": "test-offer"}},
        )
        self.assertEqual(viewer.messages[-1]["type"], "offer")
        self.assertEqual(viewer.messages[-1]["from"], "publisher")

        await hub.forward(
            invite.token,
            "viewer",
            {"type": "answer", "description": {"type": "answer", "sdp": "test-answer"}},
        )
        self.assertEqual(phone.messages[-1]["type"], "answer")
        self.assertEqual(phone.messages[-1]["from"], "viewer")

        status = await hub.room_status("first-year-ai-ds-b1")
        self.assertTrue(status[0]["publisher_connected"])
        self.assertTrue(status[0]["viewer_connected"])

    def test_http_and_websocket_routes_are_registered(self) -> None:
        admin_paths = {route.path for route in admin_router.routes}
        phone_paths = {route.path for route in camera_router.routes}
        self.assertIn("/admin/api/class-cameras/{room_id}/invite/{view}", admin_paths)
        self.assertIn("/admin/ws/class-cameras/{room_id}/{view}/{token}", admin_paths)
        self.assertIn("/admin/api/class-cameras/{room_id}/matrix/analyze/{view}", admin_paths)
        self.assertIn("/admin/api/class-cameras/{room_id}/matrix/status", admin_paths)
        self.assertIn("/camera/connect/{token}", phone_paths)
        self.assertIn("/camera/ws/{token}", phone_paths)


if __name__ == "__main__":
    unittest.main()
