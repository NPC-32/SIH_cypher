# SIH Cypher — Smart Attendance Prototype

SIH Cypher is a FastAPI prototype for student/teacher login, attendance
calendars, administrator-only door face enrollment and scanning, two-phone
classroom cameras, and classroom IN/OUT matrix tracking.

## Fastest Windows setup

1. Download or clone this repository.
2. Open the folder in VS Code.
3. Run `main.py` with any working Python installation, or enter
   `python main.py` in the terminal.
4. The PowerShell setup starts automatically in the same terminal on the first
   run. Read the message and enter `Y` to approve creation of the private
   `.venv` and dependency installation.
5. Open `http://127.0.0.1:8000/`.

The first full setup is large because InsightFace, ONNX Runtime, PyTorch, and
CUDA support are installed. Python 3.11 is installed with Windows Package
Manager when it is not already available. On computers without an NVIDIA GPU,
the setup installs CPU inference packages instead.

To install only the web dashboard without the optional AI runtime:

```powershell
.\scripts\bootstrap.ps1 -WebOnly
```

## Private configuration

The setup creates `.env` locally. Before using login, replace its local
`MONGO_URI` value with your private MongoDB connection string. Never commit
`.env`, MongoDB passwords, certificates, face images, embeddings, or biometric
exports. `.env.example` documents all supported settings without containing a
secret.

MongoDB database and collection names can be changed through `.env`. The
defaults match the current prototype layout.

## Main pages

- Home: `/`
- Student/teacher login: `/login`
- Administrator login: `/admin/login`
- Door scanner: `/admin/door-scanner`
- Face enrollment: `/admin/face-enrollment`
- Classroom cameras: `/admin/class-cameras`

Administrator pages require an administrator document in the configured
MongoDB `admins` collection. Change prototype passwords before deployment and
store password hashes rather than plaintext passwords.

## Phone camera HTTPS mode

Normal local use starts over HTTP. Camera access from other phones requires
local HTTPS certificates. Follow `HOTSPOT_CAMERA_SETUP.md`; generated
certificates and private keys stay under ignored `certs/` and must not be
uploaded.

## Repository contents

- `main.py` — automatic setup launcher and FastAPI entry point
- `routes/` — application endpoints
- `core/` — database, camera relay, and classroom matrix services
- `ai_engine/` — InsightFace and anti-spoofing integration
- `templates/`, `static/` — web interface
- `vendor/Silent-Face-Anti-Spoofing/` — MiniVision source/models and licence
- `requirements.txt` — lightweight web dependencies
- `requirements-ai.txt` — AI dependencies; GPU/CPU runtimes are selected by setup
- `tests/` — protocol and matrix tests

## Development checks

After setup:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

This repository intentionally excludes environments, generated certificates,
cache directories, recordings, database exports, and secrets.
