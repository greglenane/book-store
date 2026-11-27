from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.detector import DetectorUnavailableError
from app.schemas import DetectionDebug, DetectionResponse, ImageInfo


def make_jpeg() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (20, 10), color="white").save(buffer, format="JPEG")
    return buffer.getvalue()


def test_spine_detection_endpoint_returns_detector_response(monkeypatch):
    def fake_detect(uploaded):
        width, height = uploaded.image.size
        return DetectionResponse(
            image=ImageInfo(width=width, height=height),
            regions=[],
            debug=DetectionDebug(
                model="book-spine-detector",
                modelVersion="test",
                processingMs=1,
            ),
        )

    monkeypatch.setattr("app.main.detector.detect", fake_detect)
    client = TestClient(app)

    response = client.post(
        "/image-processing/spine-detections",
        files={"image": ("shelf.jpg", make_jpeg(), "image/jpeg")},
        data={"source": "library"},
    )

    assert response.status_code == 200
    assert response.json()["image"] == {"width": 20, "height": 10}
    assert response.json()["regions"] == []


def test_spine_detection_endpoint_rejects_unsupported_upload():
    client = TestClient(app)

    response = client.post(
        "/image-processing/spine-detections",
        files={"image": ("notes.txt", b"not an image", "text/plain")},
    )

    assert response.status_code == 400


def test_invalid_image_bytes_are_rejected():
    client = TestClient(app)
    response = client.post(
        "/image-processing/spine-detections",
        files={"image": ("broken.jpg", b"not a jpeg", "image/jpeg")},
    )
    assert response.status_code == 400


def test_missing_model_returns_actionable_service_error(monkeypatch):
    def unavailable(_uploaded):
        raise DetectorUnavailableError("Run python download_model.py")

    monkeypatch.setattr("app.main.detector.detect", unavailable)
    response = TestClient(app).post(
        "/image-processing/spine-detections",
        files={"image": ("shelf.jpg", make_jpeg(), "image/jpeg")},
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "Run python download_model.py"
