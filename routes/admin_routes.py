import asyncio
import hmac
import math
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pymongo.errors import PyMongoError

from ai_engine.face_engine import door_face_engine
from core.camera_relay import camera_relay_hub
from core.classroom_matrix import ALLOWED_MATRIX_DIRECTIONS, classroom_matrix_tracker
from core.config import templates
from core.database import (
    admins_collection,
    attendance_collection,
    classroom_movement_events_collection,
    classroom_presence_collection,
    door_scan_events_collection,
    student_monthly_collection,
    students_collection,
)


router = APIRouter(prefix="/admin", tags=["Admin"])
MAX_FRAME_BYTES = 5 * 1024 * 1024
CLASS_CAMERA_ROOMS: tuple[dict[str, str], ...] = (
    {"id": "first-year-ai-ds-b1", "year": "1st Year", "dept": "AI-DS", "batch": "B-1", "room": "ROOM001"},
    {"id": "first-year-ai-ml-b1", "year": "1st Year", "dept": "AI-ML", "batch": "B-1", "room": "ROOM002"},
    {"id": "first-year-ai-ml-b2", "year": "1st Year", "dept": "AI-ML", "batch": "B-2", "room": "ROOM003"},
    {"id": "first-year-ai-ds-b2", "year": "1st Year", "dept": "AI-DS", "batch": "B-2", "room": "ROOM004"},
    {"id": "first-year-iiot-b1", "year": "1st Year", "dept": "IIOT", "batch": "B-1", "room": "ROOM005"},
    {"id": "first-year-iiot-b2", "year": "1st Year", "dept": "IIOT", "batch": "B-2", "room": "ROOM006"},
    {"id": "first-year-ar-b1", "year": "1st Year", "dept": "AR", "batch": "B-1", "room": "ROOM007"},
    {"id": "first-year-ar-b2", "year": "1st Year", "dept": "AR", "batch": "B-2", "room": "ROOM008"},
)


def admin_is_logged_in(request: Request) -> bool:
    return request.session.get("role") == "admin" and bool(request.session.get("email"))


def _admin_profile(document: dict[str, Any]) -> dict[str, str]:
    return {
        "id": str(document.get("id") or document.get("admin_id") or document.get("_id")),
        "name": str(document.get("name") or "Administrator"),
        "email": str(document.get("email") or ""),
    }


def _normalize_embedding(value: Any) -> list[float] | None:
    if not isinstance(value, list) or not value:
        return None
    try:
        numbers = [float(item) for item in value]
    except (TypeError, ValueError):
        return None
    norm = math.sqrt(sum(item * item for item in numbers))
    if norm <= 0:
        return None
    return [item / norm for item in numbers]


def _cosine_similarity(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        return -1.0
    return sum(a * b for a, b in zip(left, right))


def _class_camera_room(room_id: str) -> dict[str, str] | None:
    return next((room for room in CLASS_CAMERA_ROOMS if room["id"] == room_id), None)


def _class_camera_payload(room: dict[str, str]) -> dict[str, Any]:
    room_id = room["id"]
    return {
        **room,
        "label": f'{room["dept"]} {room["batch"]}',
        "page_url": f"/admin/class-cameras/{room_id}",
        "api_url": f"/admin/api/class-cameras/{room_id}",
        "views": [
            {"id": "front", "label": "Front View"},
            {"id": "back", "label": "Back View"},
        ],
    }


def _phone_camera_base_url(request: Request, provided_url: str) -> str:
    candidate = (
        provided_url.strip()
        or os.getenv("CAMERA_PUBLIC_BASE_URL", "").strip()
        or str(request.base_url).rstrip("/")
    )
    parsed = urlsplit(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(status_code=400, detail="Phone camera address must be a valid HTTP or HTTPS URL")
    if parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail="Phone camera address cannot contain credentials")
    return f"{parsed.scheme}://{parsed.netloc}"


async def _record_realtime_presence(
    student: dict[str, Any],
    student_id: str,
    observed_at: datetime,
    source_event_id: str,
    source: str,
) -> str:
    """Idempotently mark one consented student present for the local date."""
    attendance_timezone = timezone(timedelta(hours=5, minutes=30), name="IST")
    local_time = observed_at.astimezone(attendance_timezone)
    attendance_date = local_time.date().isoformat()
    check_in = local_time.strftime("%H:%M:%S")
    student_name = str(student.get("name") or "Student")
    department = str(student.get("department") or student.get("dept") or "AI-DS")
    batch = str(student.get("batch") or "B-2")
    year_label = str(student.get("year") or "1st Year")
    monthly_id = f"ATT-{local_time.year}-{local_time.month:02d}-{student_id}"

    await student_monthly_collection.update_one(
        {"_id": monthly_id},
        {
            "$setOnInsert": {
                "student_id": student_id,
                "student_name": student_name,
                "month": local_time.month,
                "year": local_time.year,
            },
            "$addToSet": {"present_dates": attendance_date},
            "$pull": {
                "defaulter_records": {"date": attendance_date},
                "absent_records": {"date": attendance_date},
            },
            "$set": {
                "last_realtime_scan_at": observed_at,
                "last_realtime_source": source,
                "last_realtime_event_id": source_event_id,
            },
        },
        upsert=True,
    )

    monthly = await student_monthly_collection.find_one(
        {"_id": monthly_id},
        {"present_dates": 1, "defaulter_records": 1, "absent_records": 1},
    )
    present_count = len(monthly.get("present_dates", [])) if monthly else 0
    defaulter_count = len(monthly.get("defaulter_records", [])) if monthly else 0
    absent_count = len(monthly.get("absent_records", [])) if monthly else 0
    total_count = present_count + defaulter_count + absent_count
    await student_monthly_collection.update_one(
        {"_id": monthly_id},
        {
            "$set": {
                "summary": {
                    "total_recorded_days": total_count,
                    "present_days": present_count,
                    "defaulter_days": defaulter_count,
                    "absent_days": absent_count,
                    "attendance_percentage": round(present_count * 100 / total_count, 2) if total_count else 0,
                }
            }
        },
    )

    department_code = department.replace("-", "").replace(" ", "").upper()
    batch_code = batch.replace("-", "").replace(" ", "").upper()
    class_record_id = f"CLASS-1-{department_code}{batch_code}-{attendance_date}"
    await attendance_collection.update_one(
        {"_id": class_record_id},
        {"$pull": {"students": {"id": student_id}}},
    )
    await attendance_collection.update_one(
        {"_id": class_record_id},
        {
            "$setOnInsert": {
                "year": year_label,
                "dept": department,
                "batch": batch,
                "date": attendance_date,
            },
            "$push": {
                "students": {
                    "id": student_id,
                    "student_id": student_id,
                    "name": student_name,
                    "status": "present",
                    "check_in": check_in,
                    "reason": f"Verified by {source.replace('_', ' ')}",
                    "source": source,
                    "source_event_id": source_event_id,
                }
            },
            "$set": {"updated_at": observed_at},
        },
        upsert=True,
    )
    return attendance_date


@router.get("/login", response_class=HTMLResponse)
async def admin_login_page(request: Request) -> Response:
    if admin_is_logged_in(request):
        return RedirectResponse(url="/admin/door-scanner", status_code=303)
    return templates.TemplateResponse(request=request, name="admin_login.html")


@router.post("/login")
async def admin_login(request: Request) -> Response:
    form = await request.form()
    email = str(form.get("email") or "").strip().lower()
    password = str(form.get("password") or "")

    if not email or not password:
        return templates.TemplateResponse(
            request=request,
            name="admin_login.html",
            context={"error": "Admin email and password are required.", "email": email},
            status_code=400,
        )

    try:
        document = await admins_collection.find_one({"email": email, "active": {"$ne": False}})
    except PyMongoError:
        return templates.TemplateResponse(
            request=request,
            name="admin_login.html",
            context={"error": "The database is temporarily unavailable.", "email": email},
            status_code=503,
        )

    stored_password = str(document.get("password", "")) if document else ""
    if not document or not hmac.compare_digest(stored_password, password):
        return templates.TemplateResponse(
            request=request,
            name="admin_login.html",
            context={"error": "Invalid administrator credentials.", "email": email},
            status_code=401,
        )

    profile = _admin_profile(document)
    request.session.clear()
    request.session.update(
        {
            "role": "admin",
            "email": profile["email"],
            "user_id": profile["id"],
            "scan_token": secrets.token_urlsafe(32),
        }
    )
    return RedirectResponse(url="/admin/door-scanner", status_code=303)


@router.get("/door-scanner", response_class=HTMLResponse)
async def door_scanner_page(request: Request) -> Response:
    if not admin_is_logged_in(request):
        return RedirectResponse(url="/admin/login", status_code=303)

    try:
        document = await admins_collection.find_one({"email": request.session["email"]})
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

    if not document:
        request.session.clear()
        return RedirectResponse(url="/admin/login", status_code=303)

    scan_token = request.session.get("scan_token") or secrets.token_urlsafe(32)
    request.session["scan_token"] = scan_token
    return templates.TemplateResponse(
        request=request,
        name="admin_scanner.html",
        context={"admin": _admin_profile(document), "scan_token": scan_token},
    )


@router.get("/api/scanner-status")
async def scanner_status(request: Request) -> JSONResponse:
    if not admin_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Administrator login required")
    status = await asyncio.to_thread(door_face_engine.status)
    return JSONResponse(content=status)


@router.get("/class-cameras", response_class=HTMLResponse)
async def class_camera_directory(request: Request) -> Response:
    if not admin_is_logged_in(request):
        return RedirectResponse(url="/admin/login", status_code=303)

    rooms = [_class_camera_payload(room) for room in CLASS_CAMERA_ROOMS]
    return templates.TemplateResponse(
        request=request,
        name="admin_class_cameras.html",
        context={"rooms": rooms},
    )


@router.get("/class-cameras/{room_id}", response_class=HTMLResponse)
async def class_camera_room(request: Request, room_id: str) -> Response:
    if not admin_is_logged_in(request):
        return RedirectResponse(url="/admin/login", status_code=303)

    room = _class_camera_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Classroom camera endpoint not found")

    scan_token = request.session.get("scan_token") or secrets.token_urlsafe(32)
    request.session["scan_token"] = scan_token
    return templates.TemplateResponse(
        request=request,
        name="admin_class_camera_room.html",
        context={
            "room": _class_camera_payload(room),
            "camera_public_base_url": os.getenv("CAMERA_PUBLIC_BASE_URL", "").strip()
            or str(request.base_url).rstrip("/"),
            "scan_token": scan_token,
        },
    )


@router.get("/api/class-cameras")
async def class_camera_endpoints(request: Request) -> JSONResponse:
    if not admin_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Administrator login required")
    return JSONResponse(
        content={"rooms": [_class_camera_payload(room) for room in CLASS_CAMERA_ROOMS]}
    )


@router.get("/api/class-cameras/{room_id}")
async def class_camera_endpoint(request: Request, room_id: str) -> JSONResponse:
    if not admin_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Administrator login required")

    room = _class_camera_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Classroom camera endpoint not found")
    return JSONResponse(content=_class_camera_payload(room))


@router.post("/api/class-cameras/{room_id}/invite/{view}")
async def create_phone_camera_invite(
    request: Request,
    room_id: str,
    view: str,
    public_base_url: str = Query(""),
) -> JSONResponse:
    if not admin_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Administrator login required")
    if not _class_camera_room(room_id):
        raise HTTPException(status_code=404, detail="Classroom camera endpoint not found")
    if view not in {"front", "back"}:
        raise HTTPException(status_code=400, detail="Camera view must be front or back")

    invite = await camera_relay_hub.create_invite(
        room_id=room_id,
        view=view,
        created_by=str(request.session.get("user_id") or "admin"),
        lifetime_minutes=int(os.getenv("PHONE_CAMERA_LINK_MINUTES", "30")),
    )
    base_url = _phone_camera_base_url(request, public_base_url)
    return JSONResponse(
        content={
            "token": invite.token,
            "room_id": room_id,
            "view": view,
            "join_url": f"{base_url}/camera/connect/{invite.token}",
            "viewer_websocket_path": f"/admin/ws/class-cameras/{room_id}/{view}/{invite.token}",
            "expires_at": invite.expires_at.isoformat(),
            "secure_camera_context": base_url.startswith("https://") or "localhost" in base_url,
        }
    )


@router.get("/api/class-cameras/{room_id}/connection-status")
async def phone_camera_connection_status(request: Request, room_id: str) -> JSONResponse:
    if not admin_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Administrator login required")
    if not _class_camera_room(room_id):
        raise HTTPException(status_code=404, detail="Classroom camera endpoint not found")
    return JSONResponse(content={"connections": await camera_relay_hub.room_status(room_id)})


@router.delete("/api/class-cameras/invites/{token}")
async def revoke_phone_camera_invite(request: Request, token: str) -> JSONResponse:
    if not admin_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Administrator login required")
    return JSONResponse(content={"revoked": await camera_relay_hub.revoke(token)})


@router.post("/api/class-cameras/{room_id}/matrix/analyze/{view}")
async def analyze_classroom_matrix_frame(
    request: Request,
    room_id: str,
    view: str,
    in_direction: str = Query("bottom_to_top"),
    frame: UploadFile = File(...),
) -> JSONResponse:
    if not admin_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Administrator login required")
    if not hmac.compare_digest(
        request.headers.get("x-scan-token", ""), str(request.session.get("scan_token") or "")
    ):
        raise HTTPException(status_code=403, detail="Invalid classroom matrix session")

    room = _class_camera_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Classroom camera endpoint not found")
    if view not in {"front", "back"}:
        raise HTTPException(status_code=400, detail="Camera view must be front or back")
    if in_direction not in ALLOWED_MATRIX_DIRECTIONS:
        raise HTTPException(status_code=400, detail="Unsupported matrix entry direction")
    if frame.content_type not in {"image/jpeg", "image/png", "image/webp"}:
        raise HTTPException(status_code=415, detail="A JPEG, PNG, or WebP classroom frame is required")

    image_bytes = await frame.read(MAX_FRAME_BYTES + 1)
    await frame.close()
    if not image_bytes or len(image_bytes) > MAX_FRAME_BYTES:
        raise HTTPException(status_code=413, detail="Classroom frame must be smaller than 5 MB")

    analysis = await asyncio.to_thread(door_face_engine.detect_faces, image_bytes)
    if not analysis.ok:
        return JSONResponse(
            status_code=422,
            content={"ok": False, "code": analysis.code, "message": analysis.message},
        )

    try:
        candidates = await students_collection.find(
            {
                "active": {"$ne": False},
                "face_consent": True,
                "face_profile.enrolled": True,
                "face_profile.embedding": {"$type": "array", "$ne": []},
            },
            {
                "_id": 1,
                "id": 1,
                "student_id": 1,
                "name": 1,
                "department": 1,
                "dept": 1,
                "batch": 1,
                "face_profile.embedding": 1,
            },
        ).limit(500).to_list(length=500)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Student face profiles are unavailable") from exc

    room_dept = room["dept"].replace("-", "").lower()
    room_batch = room["batch"].replace("-", "").lower()
    eligible_candidates: list[tuple[list[float], dict[str, Any]]] = []
    for candidate in candidates:
        candidate_dept = str(candidate.get("department") or candidate.get("dept") or "")
        candidate_batch = str(candidate.get("batch") or "")
        if candidate_dept and candidate_dept.replace("-", "").replace(" ", "").lower() != room_dept:
            continue
        if candidate_batch and candidate_batch.replace("-", "").replace(" ", "").lower() != room_batch:
            continue
        embedding = _normalize_embedding(candidate.get("face_profile", {}).get("embedding"))
        if embedding:
            eligible_candidates.append((embedding, candidate))

    threshold = float(os.getenv("CLASSROOM_FACE_MATCH_THRESHOLD", "0.62"))
    ambiguity_margin = float(os.getenv("CLASSROOM_FACE_MATCH_MARGIN", "0.04"))
    recognized: dict[str, dict[str, Any]] = {}
    unknown_faces: list[dict[str, Any]] = []

    for detected in analysis.faces:
        x1, y1, x2, y2 = detected.bbox
        normalized_box = {
            "x": max(0.0, min(x1 / analysis.frame_width, 1.0)),
            "y": max(0.0, min(y1 / analysis.frame_height, 1.0)),
            "width": max(0.0, min((x2 - x1) / analysis.frame_width, 1.0)),
            "height": max(0.0, min((y2 - y1) / analysis.frame_height, 1.0)),
        }
        ranked = sorted(
            (
                (_cosine_similarity(detected.embedding, stored_embedding), candidate)
                for stored_embedding, candidate in eligible_candidates
            ),
            key=lambda item: item[0],
            reverse=True,
        )
        if (
            not ranked
            or ranked[0][0] < threshold
            or (len(ranked) > 1 and ranked[0][0] - ranked[1][0] < ambiguity_margin)
        ):
            unknown_faces.append({"bbox": normalized_box, "detection_score": detected.detection_score})
            continue

        match_score, student = ranked[0]
        student_id = str(student.get("id") or student.get("student_id") or student.get("_id"))
        current = recognized.get(student_id)
        if current and current["match_score"] >= match_score:
            continue
        recognized[student_id] = {
            "student": student,
            "match_score": match_score,
            "bbox": normalized_box,
            "detection_score": detected.detection_score,
        }

    detections: list[dict[str, Any]] = []
    movement_documents: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    for student_id, match in recognized.items():
        student = match["student"]
        box = match["bbox"]
        student_name = str(student.get("name") or "Student")
        matrix = classroom_matrix_tracker.observe(
            room_id=room_id,
            view=view,
            student_id=student_id,
            student_name=student_name,
            x=box["x"] + box["width"] / 2,
            y=box["y"] + box["height"] / 2,
            in_direction=in_direction,
            observed_at=now,
        )
        movement = matrix.get("movement")
        event_id = None
        if movement:
            event_id = f"MATRIX-{now.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8].upper()}"
            movement_documents.append(
                {
                    "_id": event_id,
                    "room_id": room_id,
                    "room": room["room"],
                    "year": room["year"],
                    "department": room["dept"],
                    "batch": room["batch"],
                    "camera_view": view,
                    "student_id": student_id,
                    "student_name": student_name,
                    "movement": movement,
                    "matrix_cell": matrix["cell"],
                    "match_score": round(match["match_score"], 4),
                    "face_consent": True,
                    "face_verified": True,
                    "liveness_verified": False,
                    "biometric_verified": True,
                    "observed_at": now,
                    "verified_by_admin_id": str(request.session.get("user_id") or "admin"),
                    "raw_image_stored": False,
                }
            )
        detections.append(
            {
                "student_id": student_id,
                "student_name": student_name,
                "match_score": round(match["match_score"], 4),
                "detection_score": match["detection_score"],
                "bbox": box,
                "matrix": matrix,
                "event_id": event_id,
            }
        )

    if movement_documents:
        try:
            await classroom_movement_events_collection.insert_many(movement_documents, ordered=False)
            for movement_document in movement_documents:
                await classroom_presence_collection.update_one(
                    {"_id": f'{room_id}:{movement_document["student_id"]}'},
                    {
                        "$set": {
                            "room_id": room_id,
                            "room": room["room"],
                            "student_id": movement_document["student_id"],
                            "student_name": movement_document["student_name"],
                            "presence": movement_document["movement"],
                            "updated_at": now,
                            "last_event_id": movement_document["_id"],
                        }
                    },
                    upsert=True,
                )
        except PyMongoError as exc:
            raise HTTPException(status_code=503, detail="Matrix movement could not be saved") from exc

    snapshot = classroom_matrix_tracker.room_snapshot(room_id)
    return JSONResponse(
        content={
            "ok": True,
            "message": analysis.message,
            "view": view,
            "matrix": {"rows": snapshot["rows"], "columns": snapshot["columns"]},
            "recognized_count": len(detections),
            "unknown_count": len(unknown_faces),
            "detections": detections,
            "unknown_faces": unknown_faces,
            "room_status": snapshot,
            "raw_image_stored": False,
            "liveness_claimed": False,
        }
    )


@router.get("/api/class-cameras/{room_id}/matrix/status")
async def classroom_matrix_status(request: Request, room_id: str) -> JSONResponse:
    if not admin_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Administrator login required")
    if not _class_camera_room(room_id):
        raise HTTPException(status_code=404, detail="Classroom camera endpoint not found")

    try:
        documents = await classroom_movement_events_collection.find(
            {"room_id": room_id},
            {"_id": 1, "student_id": 1, "student_name": 1, "movement": 1, "camera_view": 1, "matrix_cell": 1, "observed_at": 1},
        ).sort("observed_at", -1).limit(12).to_list(length=12)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Matrix history is unavailable") from exc

    recent_events = [
        {
            **{key: value for key, value in document.items() if key != "observed_at"},
            "observed_at": document.get("observed_at").isoformat() if document.get("observed_at") else None,
        }
        for document in documents
    ]
    return JSONResponse(
        content={"room_status": classroom_matrix_tracker.room_snapshot(room_id), "recent_events": recent_events}
    )


@router.post("/api/class-cameras/{room_id}/matrix/reset")
async def reset_classroom_matrix(request: Request, room_id: str) -> JSONResponse:
    if not admin_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Administrator login required")
    if not _class_camera_room(room_id):
        raise HTTPException(status_code=404, detail="Classroom camera endpoint not found")
    reset_count = classroom_matrix_tracker.reset_room(room_id)
    return JSONResponse(content={"reset": True, "tracks_cleared": reset_count})


@router.websocket("/ws/class-cameras/{room_id}/{view}/{token}")
async def admin_camera_viewer_websocket(
    websocket: WebSocket,
    room_id: str,
    view: str,
    token: str,
) -> None:
    session = websocket.scope.get("session") or {}
    if session.get("role") != "admin" or not session.get("email"):
        await websocket.close(code=1008, reason="Administrator login required")
        return

    invite = await camera_relay_hub.get_invite(token)
    if not invite or invite.room_id != room_id or invite.view != view:
        await websocket.close(code=1008, reason="Camera link invalid or expired")
        return

    await websocket.accept()
    if not await camera_relay_hub.connect(token, "viewer", websocket):
        await websocket.close(code=1008, reason="Camera link invalid or expired")
        return

    try:
        while True:
            message = await websocket.receive_json()
            if isinstance(message, dict):
                await camera_relay_hub.forward(token, "viewer", message)
    except WebSocketDisconnect:
        pass
    finally:
        await camera_relay_hub.disconnect(token, "viewer", websocket)


@router.get("/face-enrollment", response_class=HTMLResponse)
async def face_enrollment_page(request: Request) -> Response:
    if not admin_is_logged_in(request):
        return RedirectResponse(url="/admin/login", status_code=303)

    scan_token = request.session.get("scan_token") or secrets.token_urlsafe(32)
    request.session["scan_token"] = scan_token
    return templates.TemplateResponse(
        request=request,
        name="admin_enrollment.html",
        context={"scan_token": scan_token},
    )


@router.get("/api/enrollment-students")
async def enrollment_students(request: Request) -> JSONResponse:
    if not admin_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Administrator login required")

    try:
        documents = await students_collection.find(
            {
                "active": {"$ne": False},
                "name": {"$type": "string", "$ne": ""},
                "email": {"$type": "string", "$ne": ""},
            },
            {
                "_id": 1,
                "id": 1,
                "student_id": 1,
                "name": 1,
                "email": 1,
                "department": 1,
                "dept": 1,
                "batch": 1,
                "face_consent": 1,
                "face_profile.enrolled": 1,
            },
        ).sort("name", 1).to_list(length=500)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

    students = []
    for document in documents:
        student_id = str(document.get("id") or document.get("student_id") or document.get("_id"))
        students.append(
            {
                "id": student_id,
                "name": document.get("name", "Student"),
                "email": document.get("email", ""),
                "department": document.get("department") or document.get("dept") or "",
                "batch": document.get("batch", ""),
                "face_consent": bool(document.get("face_consent")),
                "enrolled": bool(document.get("face_profile", {}).get("enrolled")),
            }
        )
    return JSONResponse(content={"students": students})


@router.post("/api/enroll-face")
async def enroll_student_face(
    request: Request,
    student_id: str,
    consent_confirmed: bool,
    frame: UploadFile = File(...),
) -> JSONResponse:
    if not admin_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Administrator login required")
    if not hmac.compare_digest(
        request.headers.get("x-scan-token", ""), str(request.session.get("scan_token") or "")
    ):
        raise HTTPException(status_code=403, detail="Invalid enrollment session")
    if not consent_confirmed:
        raise HTTPException(status_code=400, detail="The student's explicit face consent must be confirmed")
    if frame.content_type not in {"image/jpeg", "image/png", "image/webp"}:
        raise HTTPException(status_code=415, detail="A JPEG, PNG, or WebP camera frame is required")

    image_bytes = await frame.read(MAX_FRAME_BYTES + 1)
    await frame.close()
    if not image_bytes or len(image_bytes) > MAX_FRAME_BYTES:
        raise HTTPException(status_code=413, detail="Camera frame must be smaller than 5 MB")

    analysis = await asyncio.to_thread(door_face_engine.analyze, image_bytes)
    if not analysis.ok or not analysis.embedding:
        return JSONResponse(
            status_code=422,
            content={
                "enrolled": False,
                "code": analysis.code,
                "message": analysis.message,
                "liveness_score": analysis.liveness_score,
            },
        )

    now = datetime.now(timezone.utc)
    identity_filter = {
        "$or": [
            {"_id": student_id},
            {"id": student_id},
            {"student_id": student_id},
        ]
    }
    try:
        student = await students_collection.find_one(identity_filter, {"name": 1, "email": 1})
        if not student:
            raise HTTPException(status_code=404, detail="Student record not found")

        await students_collection.update_one(
            identity_filter,
            {
                "$set": {
                    "face_consent": True,
                    "face_profile.enrolled": True,
                    "face_profile.face_id": f"FACE-{student_id}",
                    "face_profile.embedding": analysis.embedding,
                    "face_profile.embedding_model": os.getenv("INSIGHTFACE_MODEL", "buffalo_l"),
                    "face_profile.image_file_id": None,
                    "face_profile.image_url": None,
                    "face_profile.enrolled_at": now,
                    "face_profile.enrolled_by_admin_id": str(request.session.get("user_id")),
                    "face_profile.raw_image_stored": False,
                    "face_consent_record.confirmed": True,
                    "face_consent_record.confirmed_at": now,
                    "face_consent_record.recorded_by_admin_id": str(request.session.get("user_id")),
                }
            },
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Face enrollment could not be saved") from exc

    return JSONResponse(
        content={
            "enrolled": True,
            "message": "Face consent and InsightFace enrollment were saved successfully.",
            "student": {"id": student_id, "name": student.get("name", "Student")},
            "liveness_score": analysis.liveness_score,
            "embedding_model": os.getenv("INSIGHTFACE_MODEL", "buffalo_l"),
            "raw_image_stored": False,
        }
    )


@router.post("/api/scan")
async def scan_door_face(request: Request, frame: UploadFile = File(...)) -> JSONResponse:
    if not admin_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Administrator login required")
    if not hmac.compare_digest(
        request.headers.get("x-scan-token", ""), str(request.session.get("scan_token") or "")
    ):
        raise HTTPException(status_code=403, detail="Invalid scanner session")
    if frame.content_type not in {"image/jpeg", "image/png", "image/webp"}:
        raise HTTPException(status_code=415, detail="A JPEG, PNG, or WebP camera frame is required")

    image_bytes = await frame.read(MAX_FRAME_BYTES + 1)
    await frame.close()
    if not image_bytes or len(image_bytes) > MAX_FRAME_BYTES:
        raise HTTPException(status_code=413, detail="Camera frame must be smaller than 5 MB")

    analysis = await asyncio.to_thread(door_face_engine.analyze, image_bytes)
    if not analysis.ok or not analysis.embedding:
        return JSONResponse(
            status_code=422,
            content={
                "accepted": False,
                "code": analysis.code,
                "message": analysis.message,
                "liveness_score": analysis.liveness_score,
            },
        )

    candidates: list[dict[str, Any]] = []
    try:
        cursor = students_collection.find(
            {
                "active": {"$ne": False},
                "face_consent": True,
                "face_profile.enrolled": True,
                "face_profile.embedding": {"$type": "array", "$ne": []},
            },
            {
                "_id": 1,
                "student_id": 1,
                "id": 1,
                "name": 1,
                "email": 1,
                "department": 1,
                "dept": 1,
                "batch": 1,
                "face_profile.embedding": 1,
            },
        ).limit(500)
        candidates = await cursor.to_list(length=500)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

    ranked: list[tuple[float, dict[str, Any]]] = []
    for candidate in candidates:
        stored = _normalize_embedding(candidate.get("face_profile", {}).get("embedding"))
        if stored:
            ranked.append((_cosine_similarity(analysis.embedding, stored), candidate))
    ranked.sort(key=lambda item: item[0], reverse=True)

    threshold = float(os.getenv("FACE_MATCH_THRESHOLD", "0.65"))
    ambiguity_margin = float(os.getenv("FACE_MATCH_MARGIN", "0.05"))
    if not ranked or ranked[0][0] < threshold:
        return JSONResponse(
            status_code=404,
            content={
                "accepted": False,
                "code": "no_match",
                "message": "No consented, enrolled student matched this live face.",
                "liveness_score": analysis.liveness_score,
            },
        )

    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < ambiguity_margin:
        return JSONResponse(
            status_code=409,
            content={
                "accepted": False,
                "code": "ambiguous_match",
                "message": "The match is ambiguous. Ask the student to retry or verify manually.",
                "liveness_score": analysis.liveness_score,
            },
        )

    match_score, student = ranked[0]
    student_id = str(student.get("id") or student.get("student_id") or student.get("_id"))
    now = datetime.now(timezone.utc)
    cooldown_seconds = int(os.getenv("DOOR_SCAN_COOLDOWN_SECONDS", "30"))

    try:
        recent = await door_scan_events_collection.find_one(
            {"student_id": student_id, "scanned_at": {"$gte": now - timedelta(seconds=cooldown_seconds)}}
        )
        if recent:
            attendance_date = await _record_realtime_presence(
                student,
                student_id,
                now,
                str(recent.get("_id")),
                "door_face_scanner",
            )
            return JSONResponse(
                content={
                    "accepted": True,
                    "duplicate": True,
                    "code": "already_logged",
                    "message": f"Attendance is already marked present for {attendance_date}.",
                    "student": {"id": student_id, "name": student.get("name", "Student")},
                    "match_score": round(match_score, 4),
                    "liveness_score": analysis.liveness_score,
                    "biometric_verified": True,
                    "attendance_date": attendance_date,
                    "attendance_status": "present",
                }
            )

        event_id = f"DOOR-{now.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8].upper()}"
        await door_scan_events_collection.insert_one(
            {
                "_id": event_id,
                "student_id": student_id,
                "student_name": student.get("name", "Student"),
                "department": student.get("department") or student.get("dept"),
                "batch": student.get("batch"),
                "event": "door_entry",
                "scanned_at": now,
                "face_consent": True,
                "face_verified": True,
                "liveness_verified": True,
                "liveness_score": analysis.liveness_score,
                "match_score": round(match_score, 4),
                "biometric_verified": True,
                "verified_by_admin_id": str(request.session.get("user_id")),
                "review_status": "accepted_entry",
                "raw_image_stored": False,
            }
        )
        attendance_date = await _record_realtime_presence(
            student,
            student_id,
            now,
            event_id,
            "door_face_scanner",
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="The verified entry could not be saved") from exc

    return JSONResponse(
        content={
            "accepted": True,
            "duplicate": False,
            "code": "entry_logged",
            "message": f"Live face verified and attendance marked present for {attendance_date}.",
            "event_id": event_id,
            "student": {"id": student_id, "name": student.get("name", "Student")},
            "match_score": round(match_score, 4),
            "liveness_score": analysis.liveness_score,
            "biometric_verified": True,
            "attendance_date": attendance_date,
            "attendance_status": "present",
        }
    )
