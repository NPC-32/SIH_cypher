from datetime import date as calendar_date

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pymongo.errors import PyMongoError

from core.config import templates
from core.database import attendance_collection, teachers_collection


router = APIRouter(prefix="/teacher", tags=["Teacher"])


def teacher_profile(document: dict) -> dict:
    return {
        "name": document.get("name", "Teacher"),
        "id": str(document.get("id") or document.get("teacher_id") or document.get("_id")),
        "email": document.get("email", ""),
        "subject": document.get("subject", ""),
        "role": "teacher",
    }


def teacher_is_logged_in(request: Request) -> bool:
    return request.session.get("role") == "teacher" and bool(request.session.get("email"))


@router.get("/dashboard", response_class=HTMLResponse)
async def teacher_dashboard(request: Request) -> Response:
    if not teacher_is_logged_in(request):
        return RedirectResponse(url="/login?role=teacher", status_code=303)

    try:
        document = await teachers_collection.find_one({"email": request.session["email"]})
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

    if not document:
        request.session.clear()
        return RedirectResponse(url="/login?role=teacher", status_code=303)

    return templates.TemplateResponse(
        request=request,
        name="teacher_dashboard.html",
        context={"teacher": teacher_profile(document)},
    )


@router.get("/class-records", response_class=HTMLResponse)
async def class_records_page(
    request: Request,
    year: str,
    dept: str,
    batch: str,
) -> Response:
    if not teacher_is_logged_in(request):
        return RedirectResponse(url="/login?role=teacher", status_code=303)

    try:
        latest_record = await attendance_collection.find_one(
            {"year": year, "dept": dept, "batch": batch},
            {"_id": 0, "date": 1},
            sort=[("date", -1)],
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

    return templates.TemplateResponse(
        request=request,
        name="class_records.html",
        context={
            "year": year,
            "dept": dept,
            "batch": batch,
            "class_title": f"{dept.upper()} ({batch.upper()}) - {year}",
            "current_date": latest_record.get("date") if latest_record else calendar_date.today().isoformat(),
        },
    )


@router.get("/api/get-attendance")
async def get_attendance_data(
    request: Request,
    year: str,
    dept: str,
    batch: str,
    date: str = Query(...),
):
    if not teacher_is_logged_in(request):
        raise HTTPException(status_code=401, detail="Teacher login required")

    try:
        record = await attendance_collection.find_one(
            {"year": year, "dept": dept, "batch": batch, "date": date},
            {"_id": 0, "students": 1},
        )
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

    return JSONResponse(content={"students": record.get("students", []) if record else [], "date": date})
