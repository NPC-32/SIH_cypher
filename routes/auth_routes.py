import hmac

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pymongo.errors import PyMongoError

from core.config import templates
from core.database import students_collection, teachers_collection


router = APIRouter()


def login_response(
    request: Request,
    role: str,
    error: str,
    email: str = "",
    status_code: int = 401,
):
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"role": role, "error": error, "email": email},
        status_code=status_code,
    )


@router.get("/", response_class=HTMLResponse)
async def serve_index(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, role: str = "student"):
    selected_role = role if role in {"student", "teacher"} else "student"
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"role": selected_role},
    )


@router.post("/login")
async def process_login(
    request: Request,
    role: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
):
    if role not in {"student", "teacher"}:
        return login_response(request, "student", "Please select a valid role.", status_code=400)

    normalized_email = email.strip().lower()
    if not normalized_email or not password:
        return login_response(
            request,
            role,
            "College email and password are required.",
            normalized_email,
            400,
        )

    collection = students_collection if role == "student" else teachers_collection

    try:
        user = await collection.find_one({"email": normalized_email})
    except PyMongoError:
        return login_response(
            request,
            role,
            "The database is temporarily unavailable. Please try again.",
            normalized_email,
            503,
        )

    stored_password = str(user.get("password", "")) if user else ""
    if not user or not hmac.compare_digest(stored_password, password):
        return login_response(
            request,
            role,
            "Invalid college email or password.",
            normalized_email,
        )

    user_id = user.get("id") or user.get("student_id") or user.get("teacher_id") or user.get("_id")
    request.session.clear()
    request.session.update(
        {
            "role": role,
            "email": normalized_email,
            "user_id": str(user_id),
        }
    )

    return RedirectResponse(url=f"/{role}/dashboard", status_code=303)


@router.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/", status_code=303)
