"""Local OCR for one cropped spine. Model files are installed separately, never on requests."""

import math
import re
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .detector import UploadedImage
from .schemas import SpineTextResponse, TextCandidate


MODEL_DIRECTORY = Path(__file__).resolve().parents[1] / "models" / "ocr"
# Choose one coherent whole-crop orientation. Flipping individual words can turn
# an author's name into higher-confidence upside-down gibberish.
ROTATIONS = (0, 90, 180, 270)


class OcrUnavailableError(RuntimeError):
    pass


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" \t\r\n|_~")


def prepare_crop(image: Image.Image) -> Image.Image:
    image = image.convert("RGB").copy()
    # Cap memory and CPU cost, but enlarge very narrow spines to make small glyphs legible.
    width, height = image.size
    scale = min(3.0, max(1.0, 96 / min(width, height)), 1280 / max(width, height))
    if scale != 1:
        image = image.resize(
            (max(1, round(width * scale)), max(1, round(height * scale))), Image.Resampling.LANCZOS
        )
    return ImageOps.expand(image, border=12, fill="white")


def rank_orientation(lines):
    # Favor useful words and confidence rather than a large amount of weak OCR noise.
    weights = {}
    for text, confidence in lines:
        key = "".join(char.casefold() for char in text if char.isalnum())
        weight = min(sum(char.isalpha() for char in text), 30) * confidence
        weights[key] = max(weights.get(key, 0), weight)
    return sum(weights.values())


def select_candidates(variants) -> tuple[list[TextCandidate], int | None]:
    if not variants:
        return [], None
    rotation, lines = max(variants, key=lambda variant: rank_orientation(variant[1]))
    if not lines:
        return [], None
    # Keep one coherent orientation; combining all rotations duplicates text and mixes gibberish.
    seen = {}
    candidates = []
    for text, confidence in lines:
        key = "".join(char.casefold() for char in text if char.isalnum())
        if not key:
            continue
        if key in seen:
            index = seen[key]
            if confidence > candidates[index].confidence:
                candidates[index] = TextCandidate(
                    text=text, confidence=confidence, rotation=rotation
                )
            continue
        seen[key] = len(candidates)
        candidates.append(TextCandidate(text=text, confidence=confidence, rotation=rotation))
    return candidates, rotation if candidates else None


class SpineTextReader:
    def __init__(self, model_directory: Path = MODEL_DIRECTORY):
        self.model_directory = model_directory
        self._reader = None
        # A single cached CPU reader keeps memory bounded and avoids concurrent model mutation.
        self._lock = threading.Lock()

    def _load_reader(self):
        if self._reader is not None:
            return self._reader
        if not all(
            (self.model_directory / filename).is_file()
            for filename in ("craft_mlt_25k.pth", "english_g2.pth")
        ):
            raise OcrUnavailableError(
                "Text reader models are unavailable. Run python download_ocr_models.py in services/image-processing."
            )
        try:
            import easyocr
            import torch
        except ImportError as exc:
            raise OcrUnavailableError(
                "Install service requirements and run python download_ocr_models.py."
            ) from exc
        torch.set_num_threads(2)
        try:
            self._reader = easyocr.Reader(
                ["en"],
                gpu=False,
                model_storage_directory=str(self.model_directory),
                user_network_directory=str(self.model_directory / "user_network"),
                download_enabled=False,
                verbose=False,
            )
        except Exception as exc:
            raise OcrUnavailableError(
                "Text reader models are unavailable. Run python download_ocr_models.py in services/image-processing."
            ) from exc
        return self._reader

    def read(self, uploaded: UploadedImage) -> SpineTextResponse:
        started = time.perf_counter()
        crop = prepare_crop(uploaded.image)
        variants = []
        with self._lock:
            reader = self._load_reader()
            for rotation in ROTATIONS:
                rotated = crop.rotate(rotation, expand=True) if rotation else crop
                # Pillow supplies RGB; EasyOCR's three-channel numpy interface expects BGR.
                pixels = np.ascontiguousarray(np.asarray(rotated)[:, :, ::-1])
                results = reader.readtext(
                    pixels,
                    detail=1,
                    paragraph=False,
                    decoder="greedy",
                    batch_size=8,
                    workers=0,
                    canvas_size=1280,
                )
                lines = []
                for _box, text, confidence in results:
                    confidence = float(confidence)
                    text = clean_text(str(text))
                    if (
                        not math.isfinite(confidence)
                        or not 0.3 <= confidence <= 1
                        or sum(char.isalpha() for char in text) < 2
                    ):
                        continue
                    lines.append((text, confidence))
                variants.append((rotation, lines))
        candidates, rotation = select_candidates(variants)
        return SpineTextResponse(
            candidates=candidates,
            rawText="\n".join(candidate.text for candidate in candidates),
            selectedRotation=rotation,
            processingMs=int((time.perf_counter() - started) * 1000),
        )


text_reader = SpineTextReader()
