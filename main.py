"""Smart Attendance Portal entry point.

Run this file with any available Python installation on Windows. On the first
run it opens the project bootstrap in PowerShell, creates ``.venv``, installs
the required packages, and then relaunches this file with the project Python.
"""

from __future__ import annotations

import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys


PROJECT_ROOT = Path(__file__).resolve().parent
RUNTIME_PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
BOOTSTRAP_SCRIPT = PROJECT_ROOT / "scripts" / "bootstrap.ps1"


def _same_executable(left: Path, right: Path) -> bool:
    try:
        return left.resolve() == right.resolve()
    except OSError:
        return False


def _bootstrap_and_relaunch() -> int:
    """Prepare the private runtime and relaunch the application inside it."""
    if _same_executable(Path(sys.executable), RUNTIME_PYTHON):
        return -1

    powershell = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
    if not powershell:
        print("PowerShell is required for the automatic first-run setup.", file=sys.stderr)
        return 1
    if not BOOTSTRAP_SCRIPT.is_file():
        print(f"Setup file is missing: {BOOTSTRAP_SCRIPT}", file=sys.stderr)
        return 1

    setup = subprocess.run(
        [
            powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(BOOTSTRAP_SCRIPT),
        ],
        cwd=PROJECT_ROOT,
        check=False,
    )
    if setup.returncode != 0:
        return setup.returncode
    if not RUNTIME_PYTHON.is_file():
        print("Setup finished without creating the project Python environment.", file=sys.stderr)
        return 1

    launched = subprocess.run(
        [str(RUNTIME_PYTHON), str(Path(__file__).resolve()), *sys.argv[1:]],
        cwd=PROJECT_ROOT,
        check=False,
    )
    return launched.returncode


if __name__ == "__main__":
    relaunch_code = _bootstrap_and_relaunch()
    if relaunch_code >= 0:
        raise SystemExit(relaunch_code)


# Relative template, model, and static paths work even when main.py was opened
# from another directory or through the VS Code Run button.
os.chdir(PROJECT_ROOT)

import uvicorn
from dotenv import load_dotenv


# Load local development settings before importing database-backed routers.
load_dotenv(PROJECT_ROOT / ".env")

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from routes.admin_routes import router as admin_routes
from routes.auth_routes import router as auth_routes
from routes.camera_routes import router as camera_routes
from routes.student_routes import router as student_routes
from routes.teacher_routes import router as teacher_routes


app = FastAPI(title="Smart Face Attendance Portal")

app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SESSION_SECRET_KEY") or secrets.token_urlsafe(32),
    same_site="lax",
    https_only=os.getenv("COOKIE_SECURE", "false").lower() == "true",
    max_age=60 * 60 * 8,
)

app.mount("/static", StaticFiles(directory=PROJECT_ROOT / "static"), name="static")
app.include_router(auth_routes)
app.include_router(admin_routes)
app.include_router(camera_routes)
app.include_router(teacher_routes)
app.include_router(student_routes)


if __name__ == "__main__":
    ssl_certfile = os.getenv("SSL_CERTFILE") or None
    ssl_keyfile = os.getenv("SSL_KEYFILE") or None
    if bool(ssl_certfile) != bool(ssl_keyfile):
        raise RuntimeError("SSL_CERTFILE and SSL_KEYFILE must be configured together")

    host = os.getenv("APP_HOST", "127.0.0.1")
    port = int(os.getenv("APP_PORT", "8000"))
    scheme = "https" if ssl_certfile else "http"
    display_host = "127.0.0.1" if host == "0.0.0.0" else host
    print(f"Smart Attendance Portal: {scheme}://{display_host}:{port}")

    uvicorn.run(
        "main:app",
        host=host,
        port=port,
        reload=os.getenv("APP_RELOAD", "false").lower() == "true",
        ssl_certfile=ssl_certfile,
        ssl_keyfile=ssl_keyfile,
    )
