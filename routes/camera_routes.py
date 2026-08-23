from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response

from core.camera_relay import camera_relay_hub
from core.config import templates


router = APIRouter(prefix="/camera", tags=["Phone Camera"])


@router.get("/connect/{token}", response_class=HTMLResponse)
async def phone_camera_page(request: Request, token: str) -> Response:
    invite = await camera_relay_hub.get_invite(token)
    if not invite:
        raise HTTPException(status_code=404, detail="This camera link is invalid or expired")
    return templates.TemplateResponse(
        request=request,
        name="phone_camera.html",
        context={
            "token": token,
            "room_id": invite.room_id,
            "view": invite.view,
            "expires_at": invite.expires_at.isoformat(),
        },
    )


@router.websocket("/ws/{token}")
async def phone_camera_websocket(websocket: WebSocket, token: str) -> None:
    invite = await camera_relay_hub.get_invite(token)
    if not invite:
        await websocket.close(code=1008, reason="Camera link invalid or expired")
        return

    await websocket.accept()
    if not await camera_relay_hub.connect(token, "publisher", websocket):
        await websocket.close(code=1008, reason="Camera link invalid or expired")
        return

    try:
        while True:
            message = await websocket.receive_json()
            if isinstance(message, dict):
                await camera_relay_hub.forward(token, "publisher", message)
    except WebSocketDisconnect:
        pass
    finally:
        await camera_relay_hub.disconnect(token, "publisher", websocket)
