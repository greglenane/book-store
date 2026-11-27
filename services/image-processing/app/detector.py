import os
import time
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from .schemas import DetectionDebug, DetectionResponse, ImageInfo, NormalizedBox, SpineRegion


ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}
DEFAULT_MODEL_PATH = Path(__file__).resolve().parents[1] / "models" / "book-spine-detector.pt"
MODEL_PATH = Path(os.getenv("BOOK_SPINE_MODEL_PATH", DEFAULT_MODEL_PATH))
MODEL_VERSION = os.getenv("BOOK_SPINE_MODEL_VERSION", "prototype")
CONFIDENCE_THRESHOLD = float(os.getenv("BOOK_SPINE_CONFIDENCE", "0.25"))


@dataclass
class UploadedImage:
    image: Image.Image
    content: bytes


class DetectorUnavailableError(RuntimeError):
    pass


class InvalidImageError(ValueError):
    pass


def load_uploaded_image(content: bytes, content_type: str | None) -> UploadedImage:
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise InvalidImageError("Upload must be a JPEG, PNG, or WebP image.")

    try:
        image = Image.open(BytesIO(content))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise InvalidImageError("Upload could not be decoded as an image.") from exc

    return UploadedImage(image=ImageOps.exif_transpose(image).convert("RGB"), content=content)


def normalize_xyxy_box(box: list[float], image_width: int, image_height: int) -> NormalizedBox:
    left, top, right, bottom = box
    left = max(0.0, min(left, image_width))
    top = max(0.0, min(top, image_height))
    right = max(left, min(right, image_width))
    bottom = max(top, min(bottom, image_height))

    return NormalizedBox(
        x=left / image_width,
        y=top / image_height,
        width=(right - left) / image_width,
        height=(bottom - top) / image_height,
    )


class BookSpineDetector:
    def __init__(self, model_path: Path = MODEL_PATH):
        self.model_path = model_path
        self._model = None

    def _load_model(self):
        if self._model is not None:
            return self._model

        if not self.model_path.exists():
            raise DetectorUnavailableError(f"Model file not found: {self.model_path}")

        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise DetectorUnavailableError(
                "Install service requirements before running inference."
            ) from exc

        self._model = YOLO(str(self.model_path))
        return self._model

    def detect(self, uploaded: UploadedImage) -> DetectionResponse:
        started = time.perf_counter()
        model = self._load_model()
        width, height = uploaded.image.size
        predictions = model.predict(
            source=uploaded.image,
            conf=CONFIDENCE_THRESHOLD,
            verbose=False,
        )

        regions: list[SpineRegion] = []
        if predictions:
            boxes = predictions[0].boxes
            for index, detected_box in enumerate(boxes, start=1):
                xyxy = detected_box.xyxy[0].tolist()
                confidence = float(detected_box.conf[0])
                regions.append(
                    SpineRegion(
                        id=f"spine-{index}",
                        confidence=confidence,
                        box=normalize_xyxy_box(xyxy, width, height),
                    )
                )

        processing_ms = int((time.perf_counter() - started) * 1000)
        return DetectionResponse(
            image=ImageInfo(width=width, height=height),
            regions=regions,
            debug=DetectionDebug(
                model="book-spine-detector",
                modelVersion=MODEL_VERSION,
                processingMs=processing_ms,
            ),
        )


class PretrainedSpineDetector:
    """RF-DETR bookshelf model, running entirely on the local CPU via ONNX Runtime."""

    model_name = "rfdetr-nano-bookshelf"
    model_version = "Geraldine-v1-f0c4ef65-dedup2"

    def __init__(self, model_path: Path | None = None):
        default = DEFAULT_MODEL_PATH.parent / "rfdetr-nano-bookshelf.onnx"
        self.model_path = model_path or Path(os.getenv("BOOK_SPINE_MODEL_PATH", default))
        self._session = None
        self.confidence = float(os.getenv("BOOK_SPINE_CONFIDENCE", "0.5"))
        self.tiling = os.getenv("BOOK_SPINE_TILING", "1") == "1"

    def _load_model(self):
        if self._session is not None:
            return self._session
        if not self.model_path.exists():
            raise DetectorUnavailableError(
                "Pretrained model is missing. Run python download_model.py in services/image-processing."
            )
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise DetectorUnavailableError(
                "Install service requirements to enable CPU detection."
            ) from exc
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        try:
            self._session = ort.InferenceSession(
                str(self.model_path), sess_options=options, providers=["CPUExecutionProvider"]
            )
        except Exception as exc:
            raise DetectorUnavailableError(
                "Could not load the pretrained detector. Re-run download_model.py to verify the model."
            ) from exc
        return self._session

    def _predict(self, image: Image.Image):
        session = self._load_model()
        pixels = (
            np.asarray(image.resize((384, 384), Image.Resampling.BILINEAR), dtype=np.float32) / 255
        )
        pixels = (pixels - np.array([0.485, 0.456, 0.406], dtype=np.float32)) / np.array(
            [0.229, 0.224, 0.225], dtype=np.float32
        )
        tensor = np.transpose(pixels, (2, 0, 1))[None]
        output = dict(
            zip(
                (item.name for item in session.get_outputs()),
                session.run(None, {session.get_inputs()[0].name: tensor}),
            )
        )
        boxes = output["dets"][0]
        # The export has two dataset categories plus a final no-object logit.
        # Both dataset categories represent books; no-object must not become a detection.
        scores = (1 / (1 + np.exp(-np.clip(output["labels"][0, :, :2], -80, 80)))).max(axis=1)
        return boxes, scores

    def detect(self, uploaded: UploadedImage) -> DetectionResponse:
        started = time.perf_counter()
        width, height = uploaded.image.size

        def collect(window):
            left, top, right, bottom = window
            candidates = []
            crop = uploaded.image.crop((left, top, right, bottom))
            for rotation in (0, 90):
                variant = crop.rotate(rotation, expand=True) if rotation else crop
                boxes, scores = self._predict(variant)
                candidates.extend(
                    decode_spine_boxes(
                        boxes,
                        scores,
                        right - left,
                        bottom - top,
                        left,
                        top,
                        rotation,
                        self.confidence,
                        exclude_edges=(left > 0, top > 0, right < width, bottom < height),
                    )
                )
            return candidates

        candidates = collect((0, 0, width, height))
        full_frame = suppress_duplicate_boxes(candidates)
        if self.tiling and needs_spine_tiles(full_frame, width, height):
            # Extra crops help small spines, but introduce fragments on clear close-ups.
            tile_width, tile_height = round(width * 0.6), round(height * 0.6)
            for top in (0, height - tile_height):
                for left in (0, width - tile_width):
                    candidates.extend(collect((left, top, left + tile_width, top + tile_height)))
        regions = []
        for xyxy, score in suppress_duplicate_boxes(candidates):
            normalized = normalize_xyxy_box(xyxy, width, height)
            if normalized.width <= 0 or normalized.height <= 0:
                continue
            regions.append(
                SpineRegion(id=f"spine-{len(regions) + 1}", confidence=float(score), box=normalized)
            )

        return DetectionResponse(
            image=ImageInfo(width=width, height=height),
            regions=regions,
            debug=DetectionDebug(
                model=self.model_name,
                modelVersion=self.model_version,
                processingMs=int((time.perf_counter() - started) * 1000),
            ),
        )


def decode_spine_boxes(
    boxes,
    scores,
    width,
    height,
    left=0,
    top=0,
    rotation=0,
    threshold=0.5,
    exclude_edges=(False, False, False, False),
):
    candidates = []
    for box, score in zip(boxes, scores):
        if not np.isfinite(box).all() or not np.isfinite(score) or score < threshold:
            continue
        cx, cy, box_width, box_height = box
        if rotation == 90:
            cx, cy, box_width, box_height = 1 - cy, cx, box_height, box_width
        touches_edges = (
            cx - box_width / 2 <= 0.01,
            cy - box_height / 2 <= 0.01,
            cx + box_width / 2 >= 0.99,
            cy + box_height / 2 >= 0.99,
        )
        if any(excluded and touches for excluded, touches in zip(exclude_edges, touches_edges)):
            continue
        x1 = left + max(0, cx - box_width / 2) * width
        y1 = top + max(0, cy - box_height / 2) * height
        x2 = left + min(1, cx + box_width / 2) * width
        y2 = top + min(1, cy + box_height / 2) * height
        if x2 > x1 and y2 > y1:
            candidates.append(([float(x1), float(y1), float(x2), float(y2)], float(score)))
    return candidates


def needs_spine_tiles(candidates, width, height):
    if max(width, height) <= 1400:
        return False
    if not candidates:
        return True
    # Use scale, not an expected number of books. Clear close-ups need no extra views.
    short_sides = [
        min((box[2] - box[0]) / width, (box[3] - box[1]) / height) for box, _ in candidates
    ]
    return float(np.median(short_sides)) < 0.04


def boxes_are_duplicates(box, other, threshold):
    width, height = box[2] - box[0], box[3] - box[1]
    other_width, other_height = other[2] - other[0], other[3] - other[1]
    area, other_area = width * height, other_width * other_height
    if min(area, other_area) <= 0:
        return False
    overlap_x = max(0, min(box[2], other[2]) - max(box[0], other[0]))
    overlap_y = max(0, min(box[3], other[3]) - max(box[1], other[1]))
    intersection = overlap_x * overlap_y
    if intersection / (area + other_area - intersection) > threshold:
        return True

    # IoU misses a shorter crop of the same spine. Require alignment across the
    # spine's narrow axis so overlapping neighboring books remain separate.
    larger = box if area >= other_area else other
    larger_width, larger_height = larger[2] - larger[0], larger[3] - larger[1]
    if larger_height >= 1.5 * larger_width:
        narrow, other_narrow = width, other_width
        centers = abs((box[0] + box[2] - other[0] - other[2]) / 2)
    elif larger_width >= 1.5 * larger_height:
        narrow, other_narrow = height, other_height
        centers = abs((box[1] + box[3] - other[1] - other[3]) / 2)
    else:
        return False
    return (
        min(narrow, other_narrow) / max(narrow, other_narrow) >= 0.65
        and centers <= 0.25 * min(narrow, other_narrow)
        and intersection / min(area, other_area) >= 0.8
    )


def suppress_duplicate_boxes(candidates, threshold=0.5):
    kept = []
    for box, score in sorted(candidates, key=lambda item: item[1], reverse=True):
        matches = [
            index
            for index, (other, _) in enumerate(kept)
            if boxes_are_duplicates(box, other, threshold)
        ]
        if not matches:
            kept.append((box, score))
            continue
        group = [(box, score), *(kept[index] for index in matches)]
        # Preserve the actual most complete prediction rather than synthesizing a
        # union box or keeping a high-confidence fragment of a complete spine.
        representative = max(
            group, key=lambda item: ((item[0][2] - item[0][0]) * (item[0][3] - item[0][1]), item[1])
        )
        kept = [item for index, item in enumerate(kept) if index not in matches]
        kept.append(representative)
    return sorted(kept, key=lambda item: item[1], reverse=True)


BACKEND = os.getenv("BOOK_SPINE_BACKEND", "onnx")
if BACKEND not in {"onnx", "yolo"}:
    raise ValueError("BOOK_SPINE_BACKEND must be onnx or yolo")
detector = PretrainedSpineDetector() if BACKEND == "onnx" else BookSpineDetector()
