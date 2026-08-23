import importlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any


@dataclass
class ScanResult:
    ok: bool
    code: str
    message: str
    embedding: list[float] | None = None
    liveness_score: float | None = None
    face_count: int = 0


@dataclass
class DetectedFace:
    embedding: list[float]
    bbox: list[float]
    detection_score: float


@dataclass
class MultiFaceResult:
    ok: bool
    code: str
    message: str
    faces: list[DetectedFace]
    frame_width: int = 0
    frame_height: int = 0


class DoorFaceEngine:
    """Lazy InsightFace + Silent-Face-Anti-Spoofing adapter.

    Models are loaded only when the admin scanner is used, so the rest of the
    portal can run without the optional AI packages. All readiness failures are
    fail-closed and therefore cannot approve a door scan.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._inference_lock = Lock()
        self._initialized = False
        self._ready = False
        self._error = "The scanner engine has not been initialized."
        self._face_app: Any = None
        self._anti_spoof_model: Any = None
        self._cropper: Any = None
        self._parse_model_name: Any = None
        self._anti_spoof_models: list[Path] = []
        self._cv2: Any = None
        self._np: Any = None
        self._torch: Any = None
        self._active_face_providers: list[str] = []
        self._dll_directory_handles: list[Any] = []

    def _initialize(self) -> None:
        if self._initialized:
            return

        with self._lock:
            if self._initialized:
                return

            try:
                repo_dir = Path(os.getenv("ANTI_SPOOF_REPO_DIR", "vendor/Silent-Face-Anti-Spoofing"))
                model_dir = Path(os.getenv("ANTI_SPOOF_MODEL_DIR", str(repo_dir / "resources" / "anti_spoof_models")))
                if not repo_dir.is_dir():
                    raise RuntimeError(f"Anti-spoof repository not found at {repo_dir}.")
                if not model_dir.is_dir():
                    raise RuntimeError(f"Anti-spoof model directory not found at {model_dir}.")

                self._cv2 = importlib.import_module("cv2")
                self._np = importlib.import_module("numpy")
                self._torch = importlib.import_module("torch")

                # CUDA PyTorch wheels bundle the NVIDIA runtime DLLs in
                # torch/lib. Make that directory visible before ONNX Runtime
                # loads its CUDA provider on Windows.
                if os.name == "nt":
                    torch_lib = Path(self._torch.__file__).resolve().parent / "lib"
                    if torch_lib.is_dir():
                        torch_lib_text = str(torch_lib)
                        self._dll_directory_handles.append(os.add_dll_directory(torch_lib_text))
                        path_entries = os.environ.get("PATH", "").split(os.pathsep)
                        if torch_lib_text not in path_entries:
                            os.environ["PATH"] = torch_lib_text + os.pathsep + os.environ.get("PATH", "")

                insightface_app = importlib.import_module("insightface.app")

                providers = [
                    item.strip()
                    for item in os.getenv(
                        "INSIGHTFACE_PROVIDERS",
                        "CUDAExecutionProvider,CPUExecutionProvider",
                    ).split(",")
                    if item.strip()
                ]
                self._face_app = insightface_app.FaceAnalysis(
                    name=os.getenv("INSIGHTFACE_MODEL", "buffalo_l"),
                    providers=providers,
                )
                context_id = int(os.getenv("INSIGHTFACE_CTX_ID", "0"))
                self._face_app.prepare(ctx_id=context_id, det_size=(640, 640))

                active_providers: set[str] = set()
                for model in self._face_app.models.values():
                    session = getattr(model, "session", None)
                    if session and hasattr(session, "get_providers"):
                        active_providers.update(session.get_providers())
                self._active_face_providers = sorted(active_providers)
                # Prefer CUDA when available, while allowing the GitHub package
                # to run on judge/demo computers that only have CPU inference.
                require_gpu = os.getenv("INSIGHTFACE_REQUIRE_GPU", "false").lower() == "true"
                if require_gpu and "CUDAExecutionProvider" not in active_providers:
                    raise RuntimeError("InsightFace CUDA initialization failed; CPU fallback was refused.")

                repo_text = str(repo_dir.resolve())
                if repo_text not in sys.path:
                    sys.path.insert(0, repo_text)

                predictor_module = importlib.import_module("src.anti_spoof_predict")
                crop_module = importlib.import_module("src.generate_patches")
                utility_module = importlib.import_module("src.utility")

                device_id = int(os.getenv("ANTI_SPOOF_DEVICE_ID", "0"))
                detector_dir = repo_dir / "resources" / "detection_model"
                deploy_file = detector_dir / "deploy.prototxt"
                caffe_file = detector_dir / "Widerface-RetinaFace.caffemodel"
                if not deploy_file.is_file() or not caffe_file.is_file():
                    raise RuntimeError(f"Anti-spoof detection model files are missing from {detector_dir}.")

                # MiniVision's constructor uses paths relative to the process
                # working directory. Build the same predictor with absolute
                # detector paths so the web server can run from any directory.
                predictor_class = predictor_module.AntiSpoofPredict
                self._anti_spoof_model = predictor_class.__new__(predictor_class)
                self._anti_spoof_model.detector = self._cv2.dnn.readNetFromCaffe(
                    str(deploy_file.resolve()), str(caffe_file.resolve())
                )
                self._anti_spoof_model.detector_confidence = 0.6
                self._anti_spoof_model.device = self._torch.device(
                    f"cuda:{device_id}" if self._torch.cuda.is_available() else "cpu"
                )
                self._cropper = crop_module.CropImage()
                self._parse_model_name = utility_module.parse_model_name
                self._anti_spoof_models = sorted(
                    path for path in model_dir.iterdir() if path.is_file() and path.suffix in {".pth", ".onnx"}
                )
                if not self._anti_spoof_models:
                    raise RuntimeError(f"No anti-spoof model files were found in {model_dir}.")

                self._ready = True
                self._error = ""
            except Exception as exc:  # Optional native/model dependencies vary by deployment.
                self._ready = False
                self._error = str(exc)
            finally:
                self._initialized = True

    def status(self) -> dict[str, Any]:
        self._initialize()
        return {
            "ready": self._ready,
            "face_engine": "InsightFace",
            "liveness_engine": "Silent-Face-Anti-Spoofing",
            "model": os.getenv("INSIGHTFACE_MODEL", "buffalo_l"),
            "providers": self._active_face_providers,
            "liveness_device": str(self._anti_spoof_model.device) if self._anti_spoof_model else None,
            "message": "Face matching and liveness are ready." if self._ready else self._error,
        }

    def analyze(self, image_bytes: bytes) -> ScanResult:
        self._initialize()
        if not self._ready:
            return ScanResult(False, "engine_not_ready", self._error)

        image_array = self._np.frombuffer(image_bytes, dtype=self._np.uint8)
        frame = self._cv2.imdecode(image_array, self._cv2.IMREAD_COLOR)
        if frame is None:
            return ScanResult(False, "invalid_image", "The captured camera frame could not be decoded.")

        with self._inference_lock:
            faces = self._face_app.get(frame)
            if len(faces) != 1:
                message = "No face detected. Look directly at the camera." if not faces else "Only one person may enter the scanner frame."
                return ScanResult(False, "face_count", message, face_count=len(faces))
            liveness = self._check_liveness(frame)
        if not liveness["is_real"]:
            return ScanResult(
                False,
                "spoof_rejected",
                "Liveness check failed. Use a live camera view, not a photo or screen.",
                liveness_score=liveness["score"],
                face_count=1,
            )

        embedding = self._np.asarray(faces[0].embedding, dtype=self._np.float32)
        norm = float(self._np.linalg.norm(embedding))
        if norm <= 0:
            return ScanResult(False, "invalid_embedding", "The face embedding could not be generated.", face_count=1)

        normalized = (embedding / norm).tolist()
        return ScanResult(
            True,
            "verified_live_face",
            "Live face captured successfully.",
            embedding=normalized,
            liveness_score=liveness["score"],
            face_count=1,
        )

    def detect_faces(self, image_bytes: bytes, max_faces: int = 60) -> MultiFaceResult:
        """Detect and embed multiple faces from an already-live classroom feed.

        Classroom sampling intentionally does not claim per-face anti-spoofing.
        It identifies only students who already granted consent and enrolled a
        face profile; the entrance scanner remains the liveness checkpoint.
        """
        self._initialize()
        if not self._ready:
            return MultiFaceResult(False, "engine_not_ready", self._error, [])

        image_array = self._np.frombuffer(image_bytes, dtype=self._np.uint8)
        frame = self._cv2.imdecode(image_array, self._cv2.IMREAD_COLOR)
        if frame is None:
            return MultiFaceResult(False, "invalid_image", "The classroom frame could not be decoded.", [])

        frame_height, frame_width = frame.shape[:2]
        with self._inference_lock:
            raw_faces = self._face_app.get(frame)

        raw_faces = sorted(
            raw_faces,
            key=lambda face: float(getattr(face, "det_score", 0.0)),
            reverse=True,
        )[:max_faces]
        detections: list[DetectedFace] = []
        for face in raw_faces:
            embedding = self._np.asarray(face.embedding, dtype=self._np.float32)
            norm = float(self._np.linalg.norm(embedding))
            if norm <= 0:
                continue
            bbox = self._np.asarray(face.bbox, dtype=self._np.float32).tolist()
            detections.append(
                DetectedFace(
                    embedding=(embedding / norm).tolist(),
                    bbox=[float(value) for value in bbox[:4]],
                    detection_score=round(float(getattr(face, "det_score", 0.0)), 4),
                )
            )

        return MultiFaceResult(
            True,
            "faces_detected",
            f"Detected {len(detections)} face(s) in the classroom frame.",
            detections,
            frame_width=frame_width,
            frame_height=frame_height,
        )

    def _check_liveness(self, frame: Any) -> dict[str, Any]:
        prediction = self._np.zeros((1, 3), dtype=self._np.float32)
        bounding_box = self._anti_spoof_model.get_bbox(frame)

        for model_path in self._anti_spoof_models:
            height, width, model_type, scale = self._parse_model_name(model_path.name)
            params = {
                "org_img": frame,
                "bbox": bounding_box,
                "scale": scale,
                "out_w": width,
                "out_h": height,
                "crop": True,
            }
            if scale is None:
                params["crop"] = False
            cropped = self._cropper.crop(**params)
            prediction += self._anti_spoof_model.predict(cropped, str(model_path))

        averaged = prediction / len(self._anti_spoof_models)
        label = int(self._np.argmax(averaged))
        score = float(averaged[0][label])
        minimum_score = float(os.getenv("LIVENESS_MIN_SCORE", "0.80"))
        return {"is_real": label == 1 and score >= minimum_score, "score": round(score, 4)}


door_face_engine = DoorFaceEngine()
