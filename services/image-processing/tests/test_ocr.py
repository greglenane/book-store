from io import BytesIO
import os

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from app.detector import UploadedImage
from app.main import app
from app.ocr import (
    OcrUnavailableError,
    SpineTextReader,
    clean_text,
    prepare_crop,
    select_candidates,
)
from app.schemas import SpineTextResponse, TextCandidate


def jpeg():
    buffer = BytesIO()
    Image.new("RGB", (20, 10), "white").save(buffer, "JPEG")
    return buffer.getvalue()


def test_text_endpoint_reads_the_uploaded_crop_and_returns_separate_ocr_confidence(monkeypatch):
    def read(uploaded):
        assert uploaded.image.size == (20, 10)
        return SpineTextResponse(
            candidates=[TextCandidate(text="The Hobbit", confidence=0.87, rotation=90)],
            rawText="The Hobbit",
            selectedRotation=90,
            processingMs=12,
        )

    monkeypatch.setattr("app.main.text_reader.read", read)
    response = TestClient(app).post(
        "/image-processing/spine-text", files={"image": ("spine.jpg", jpeg(), "image/jpeg")}
    )
    assert response.status_code == 200
    assert response.json()["candidates"] == [
        {"text": "The Hobbit", "confidence": 0.87, "rotation": 90}
    ]


@pytest.mark.parametrize("content,mime", [(b"broken", "image/jpeg"), (b"text", "text/plain")])
def test_text_endpoint_rejects_invalid_images(content, mime):
    response = TestClient(app).post(
        "/image-processing/spine-text", files={"image": ("bad", content, mime)}
    )
    assert response.status_code == 400


def test_missing_ocr_models_have_actionable_503(monkeypatch):
    def read(_uploaded):
        raise OcrUnavailableError("Run python download_ocr_models.py")

    monkeypatch.setattr("app.main.text_reader.read", read)
    response = TestClient(app).post(
        "/image-processing/spine-text", files={"image": ("spine.jpg", jpeg(), "image/jpeg")}
    )
    assert response.status_code == 503
    assert "download_ocr_models.py" in response.json()["detail"]


def test_missing_models_are_reported_before_attempting_downloads(tmp_path):
    with pytest.raises(OcrUnavailableError, match="download_ocr_models.py"):
        SpineTextReader(tmp_path)._load_reader()
    assert list(tmp_path.iterdir()) == []


def test_preparation_caps_resolution_and_pads_without_changing_original():
    image = Image.new("RGB", (300, 6000), "black")
    prepared = prepare_crop(image)
    assert max(prepared.size) <= 1304
    assert image.size == (300, 6000)
    assert prepared.getpixel((0, 0)) == (255, 255, 255)


def test_text_cleanup_preserves_title_punctuation_and_author_accents():
    assert (
        clean_text("  One\n Hundred  Years: García Márquez |_ ")
        == "One Hundred Years: García Márquez"
    )


def test_selects_one_coherent_orientation_and_removes_repeated_lines():
    candidates, rotation = select_candidates(
        [
            (0, [("xx", 0.31)]),
            (90, [("THE HOBBIT", 0.95), ("J.R.R. Tolkien", 0.9), ("the hobbit", 0.8)]),
            (180, []),
            (270, [("Hob", 0.4)]),
        ]
    )
    assert rotation == 90
    assert [candidate.text for candidate in candidates] == ["THE HOBBIT", "J.R.R. Tolkien"]


def test_no_text_is_an_empty_success_not_an_invented_title():
    class BlankReader:
        def readtext(self, _pixels, **_options):
            return []

    reader = SpineTextReader()
    reader._reader = BlankReader()
    result = reader.read(UploadedImage(Image.new("RGB", (40, 200)), b""))
    assert result.candidates == []
    assert result.rawText == ""
    assert result.selectedRotation is None


def test_rotations_and_filters_are_applied_to_each_crop():
    class Reader:
        def __init__(self):
            self.calls = []

        def readtext(self, pixels, **options):
            self.calls.append(pixels.shape[:2])
            assert options["workers"] == 0
            assert "rotation_info" not in options
            if len(self.calls) == 2:
                return [
                    (None, "BRANDON SANDERSON", 0.95),
                    (None, "???", 0.99),
                    (None, "1234", 0.99),
                    (None, "weak", 0.1),
                    (None, "invalid", float("nan")),
                ]
            return [(None, "xx", 0.31)]

    fake = Reader()
    reader = SpineTextReader()
    reader._reader = fake
    result = reader.read(UploadedImage(Image.new("RGB", (40, 200)), b""))
    assert len(fake.calls) == 4
    assert fake.calls[0] == fake.calls[2]
    assert fake.calls[1] == fake.calls[3] == tuple(reversed(fake.calls[0]))
    assert result.selectedRotation == 90
    assert [candidate.text for candidate in result.candidates] == ["BRANDON SANDERSON"]
    assert result.candidates[0].confidence == 0.95


def test_duplicate_word_confidence_keeps_best_observation_without_inflating_orientation_score():
    candidates, rotation = select_candidates(
        [
            (0, [("xx", 0.8)] * 20),
            (90, [("The Hobbit", 0.6), ("THE HOBBIT", 0.95)]),
        ]
    )
    assert rotation == 90
    assert len(candidates) == 1
    assert candidates[0].confidence == 0.95


def test_colored_spine_pixels_are_converted_from_pillow_rgb_to_easyocr_bgr():
    class Reader:
        def readtext(self, pixels, **_options):
            assert pixels.flags.c_contiguous
            assert tuple(pixels[12, 12]) == (200, 40, 10)
            return []

    reader = SpineTextReader()
    reader._reader = Reader()
    reader.read(UploadedImage(Image.new("RGB", (20, 100), (10, 40, 200)), b""))


@pytest.fixture(scope="module")
def real_reader():
    return SpineTextReader()


@pytest.mark.skipif(
    os.getenv("BOOK_STORE_RUN_OCR_INTEGRATION") != "1",
    reason="Set BOOK_STORE_RUN_OCR_INTEGRATION=1 with OCR models installed",
)
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_real_ocr_reads_title_and_author_in_each_direction(real_reader, rotation):
    image = Image.new("RGB", (700, 150), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=40)
    draw.text((20, 10), "THE HOBBIT", font=font, fill="black")
    draw.text((20, 70), "J R R TOLKIEN", font=font, fill="black")
    result = real_reader.read(UploadedImage(image.rotate(rotation, expand=True), b""))
    text = result.rawText.casefold()
    assert "hobbit" in text
    assert "tolkien" in text
