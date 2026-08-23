import os

from motor.motor_asyncio import AsyncIOMotorClient


# Set MONGO_URI in the deployment environment. Never commit the Atlas password.
MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")

client = AsyncIOMotorClient(
    MONGO_URI,
    serverSelectionTimeoutMS=5000,
    uuidRepresentation="standard",
)

# Atlas layout shown in MongoDB Compass.
student_db = client[os.getenv("STUDENT_DB_NAME", "student")]
teacher_db = client[os.getenv("TEACHER_DB_NAME", "teacher")]
attendance_db = client[os.getenv("ATTENDANCE_DB_NAME", "smart_attendance")]

students_collection = student_db[os.getenv("STUDENT_COLLECTION_NAME", "ai-ds")]
teachers_collection = teacher_db[os.getenv("TEACHER_COLLECTION_NAME", "teachers")]
admins_collection = attendance_db[os.getenv("ADMIN_COLLECTION_NAME", "admins")]
attendance_collection = attendance_db[
    os.getenv("ATTENDANCE_COLLECTION_NAME", "class_attendance_records_2026_08_21")
]
student_monthly_collection = attendance_db[
    os.getenv("STUDENT_MONTHLY_COLLECTION_NAME", "student_attendance_august_2026")
]
door_scan_events_collection = attendance_db[
    os.getenv("DOOR_SCAN_EVENTS_COLLECTION_NAME", "door_scan_events")
]
classroom_movement_events_collection = attendance_db[
    os.getenv("CLASSROOM_MOVEMENT_EVENTS_COLLECTION_NAME", "classroom_movement_events")
]
classroom_presence_collection = attendance_db[
    os.getenv("CLASSROOM_PRESENCE_COLLECTION_NAME", "classroom_presence")
]
