# Admin Door Scanner Setup

The portal keeps the door scanner separate from student and faculty access.
It combines InsightFace for detection and face embeddings with MiniVision's
Silent-Face-Anti-Spoofing model for liveness. Both checks must pass.

## 1. Administrator data

In MongoDB Compass, create/select:

- Database: `smart_attendance`
- Collection: `admins`

The prototype administrator is already stored in MongoDB, so no local import
file is required. Change the prototype password before a real deployment and
replace plaintext passwords with password hashes.

## 2. Install the optional AI runtime

Run `python main.py` and approve the first-run PowerShell prompt. It creates
`.venv` inside the project and installs the web, InsightFace, anti-spoofing,
and appropriate NVIDIA GPU or CPU dependencies. The old
`setup_gpu_environment.ps1` name remains as a compatibility shortcut.

The distributable already includes the required MiniVision source, model
files, and licence under:

`vendor/Silent-Face-Anti-Spoofing`

Its model files are stored under:

`vendor/Silent-Face-Anti-Spoofing/resources/anti_spoof_models`

The location can instead be configured with `ANTI_SPOOF_REPO_DIR` and
`ANTI_SPOOF_MODEL_DIR`. InsightFace uses the `buffalo_l` model with the CUDA
provider and CPU fallback.

## 3. Enroll only consented students

The scanner considers a student only when all of these fields are present:

```json
{
  "face_consent": true,
  "face_profile": {
    "enrolled": true,
    "embedding": [0.0123, -0.0456],
    "embedding_model": "buffalo_l"
  }
}
```

The real embedding contains hundreds of numeric values and must be generated
from an enrollment capture using the same InsightFace model. Do not type a
dummy embedding: it will not match a real face. The system does not need to
store a JPG/PNG of the student's face. Keeping only the embedding reduces raw
image exposure. If an enrollment image must be retained, encrypt it in private
object storage and store only its protected file identifier in MongoDB.

## 4. Scanner behavior

- Admin page: `/admin/login`
- Scanner page: `/admin/door-scanner`
- Enrollment page: `/admin/face-enrollment`
- Accepted events: `smart_attendance.door_scan_events`
- Raw camera frame saved: no
- Biometric result: `true` as a clearly labeled prototype flag
- Default face-match threshold: `0.65`
- Default liveness threshold: `0.80`

The scanner rejects unavailable models, photos/screens, zero or multiple
faces, students without consent, unenrolled students, weak matches, and
ambiguous matches. It records an entry event only; absence and defaulter status
remain teacher-reviewed decisions.
