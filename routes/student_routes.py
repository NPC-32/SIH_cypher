from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pymongo.errors import PyMongoError

from core.config import templates
from core.database import student_monthly_collection, students_collection


router = APIRouter(prefix="/student", tags=["Student"])


def student_is_logged_in(request: Request) -> bool:
    return request.session.get("role") == "student" and bool(request.session.get("email"))


def student_profile(document: dict) -> dict:
    name = str(document.get("name") or document.get("student_name") or "Student")
    return {
        "name": name,
        "id": str(
            document.get("id")
            or document.get("student_id")
            or document.get("_id")
            or ""
        ),
        "email": str(document.get("email") or ""),
        "role": "student",
    }


def attendance_logs(document: dict | None) -> dict[str, dict]:
    if not document:
        return {}

    logs: dict[str, dict] = {}

    for attendance_date in document.get("present_dates", []):
        date_key = str(attendance_date)
        if date_key:
            logs[date_key] = {"status": "present", "subjects": []}

    for record in document.get("defaulter_records", []):
        if not isinstance(record, dict) or not record.get("date"):
            continue
        date_key = str(record["date"])
        logs[date_key] = {
            "status": "defaulter",
            "reason": str(record.get("reason") or "Attendance irregularity recorded."),
            "marked_by": str(record.get("marked_by") or ""),
            "subjects": record.get("subjects", [])
            if isinstance(record.get("subjects"), list)
            else [],
        }

    for record in document.get("absent_records", []):
        if not isinstance(record, dict) or not record.get("date"):
            continue
        date_key = str(record["date"])
        logs[date_key] = {
            "status": "absent",
            "reason": str(record.get("reason") or "No verified attendance recorded."),
            "subjects": record.get("subjects", [])
            if isinstance(record.get("subjects"), list)
            else [],
        }

    return logs


@router.get("/dashboard", response_class=HTMLResponse)
async def student_dashboard(request: Request) -> Response:
    if not student_is_logged_in(request):
        return RedirectResponse(url="/login?role=student", status_code=303)

    try:
        document = await students_collection.find_one({"email": request.session["email"]})
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

    if not document:
        request.session.clear()
        return RedirectResponse(url="/login?role=student", status_code=303)

    return templates.TemplateResponse(
        request=request,
        name="student_dashboard.html",
        context={"student": student_profile(document)},
    )


@router.get("/api/monthly-logs")
async def get_monthly_attendance(
    request: Request,
    month: int = Query(8, ge=1, le=12),
    year: int = Query(2026, ge=2000, le=2100),
) -> JSONResponse:
    if not student_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Student login required")

    student_id = str(request.session.get("user_id") or "")
    if not student_id:
        request.session.clear()
        raise HTTPException(status_code=401, detail="Student login required")

    try:
        document = await student_monthly_collection.find_one(
            {"student_id": student_id, "month": month, "year": year},
            {"_id": 0},
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

    return JSONResponse(
        content={
            "student_id": student_id,
            "month": month,
            "year": year,
            "logs": attendance_logs(document),
            "summary": document.get("summary", {}) if document else {},
        }
    )
