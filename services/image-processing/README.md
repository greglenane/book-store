# Image Processing Service

FastAPI service for detecting individual book spines in full shelf photos.

## Setup

Use Python 3.12. The working local environment is `.venv-detector`; the older `.venv` used Python 3.14 and is not used by this setup. From the repository root:

```powershell
uv venv --python 3.12 services/image-processing/.venv-detector
uv pip install --python services/image-processing/.venv-detector/Scripts/python.exe -r services/image-processing/requirements-dev.txt
& .\services\image-processing\.venv-detector\Scripts\python.exe services/image-processing/download_model.py
& .\services\image-processing\.venv-detector\Scripts\python.exe services/image-processing/download_ocr_models.py
```

The default backend is a pretrained RF-DETR bookshelf model running locally on CPU. Model source, version, checksum, license, and limitations are documented in [models/README.md](models/README.md). The downloader does not upload photos. Downloaded weights are ignored by Git.

## Train

Custom training is optional; the pretrained backend works before labeling the local photos. To train your own YOLO model later, add YOLO-format shelf images and labels under `datasets/book-spines/`, then run from the service directory:

```powershell
.\.venv-detector\Scripts\python.exe validate_dataset.py
.\.venv-detector\Scripts\python.exe train.py
```

Each photo needs a matching annotation file: for example, `images/train/1.jpeg` needs `labels/train/1.txt`. Each line contains `0 center_x center_y width height`, with coordinates normalized to the image dimensions. Class `0` means `book_spine`. Empty files are allowed for deliberately labeled photos with no books, but both train and validation sets must contain positive examples. Use a bounding-box labeling tool to mark each visible spine, then export YOLO detection labels into the corresponding split.

The current local dataset has 20 training photos and 6 validation photos, with no annotation files yet. Do not train on these photos until they are labeled. Validation reports missing labels, unsupported class IDs, non-finite coordinates, and boxes outside the image. It checks annotation structure, not visual accuracy. `train.py` runs this check before loading YOLO and resolves the dataset directory absolutely so training does not depend on YOLO's global dataset settings.

The training script writes the best weights to `models/book-spine-detector.pt`. Set `$env:BOOK_SPINE_BACKEND = "yolo"` before starting the API to select them. Without this setting, the service uses the pretrained ONNX model.

## Run

```powershell
.\.venv-detector\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

The Android emulator can reach this service at `http://10.0.2.2:8000`. A physical iPhone must use the computer's LAN IP in `EXPO_PUBLIC_DETECTION_API_BASE_URL`, on the same network. `GET /health` checks connectivity; `POST /image-processing/spine-detections` performs inference.

Inference runs in a worker thread so the API event loop remains responsive. iPhone EXIF orientation is applied before detecting boxes. The pretrained backend uses full-frame and rotated passes, with overlapping crops added only when the detected spines appear small. Internal crop-edge fragments are discarded, and aligned partial boxes within a full spine are removed as duplicates. Expect roughly a few seconds per large photo on CPU; this is an initial detector with missed and duplicate boxes, not a finished recognition system.

## English spine OCR

`POST /image-processing/spine-text` accepts one cropped JPEG/PNG/WebP in multipart field `image`. The app crops locally from the original photo using the dimensions returned by detection, sends one crop at a time, and keeps results mapped to the original spine IDs. The service returns `candidates` (text, OCR confidence, whole-crop rotation), `rawText`, `selectedRotation`, `processingMs`, and `engine`. Empty candidates mean no readable text; this is not an API failure. Missing models return HTTP 503 with setup instructions; malformed uploads return HTTP 400.

EasyOCR 1.7.2 runs locally on CPU with a cached English reader and explicit model setup. It never downloads weights during a request. RGB crops are padded, narrow crops may be enlarged, and the longest edge is capped at 1280 pixels before padding. Four whole-crop rotations are read; low-confidence/non-letter noise is filtered, duplicates are removed, and one coherent orientation is selected. Whole-crop rotation is deliberately used instead of independent word flips, which produced incorrect author names during real-photo checks. Text is not classified as a confirmed title/author or matched to external book metadata.

The cached reader is protected by a lock and uses two CPU threads; the mobile app processes spines sequentially with a 60-second per-crop request timeout. Cancellation stops new crop requests and preserves completed results. An in-flight server computation can finish its current crop after the phone cancels. Large or angled spines can take several seconds; multi-book scans may take minutes. No API keys or Apple membership are required. Unsupported languages and stylized fonts may produce errors even with high confidence.

Run `.\.venv-detector\Scripts\python.exe preview_text.py path/to/photo.jpg --limit 5` from this directory for real local inference. It saves review JSON under ignored `runs/text-review.json`. The limit applies only to this diagnostic command; the app processes all returned detections unless stopped.

Use `.\.venv-detector\Scripts\python.exe preview_detections.py path/to/photo.jpg` to save local box overlays and JSON under `runs/previews/`. The background service started during development logs to `runs/api.stdout.log` and `runs/api.stderr.log`.

## Test

```powershell
.\.venv-detector\Scripts\python.exe -m pytest tests
```

The dataset checks can also be tested without installing the inference dependencies:

```powershell
.\.venv-detector\Scripts\python.exe -m unittest discover -s tests -p test_dataset.py -v
```

Install development tools from `requirements-dev.txt`. Format Python with `.\.venv-detector\Scripts\ruff.exe format .` and lint it with `.\.venv-detector\Scripts\ruff.exe check .` from this directory. Tests cover API errors, iPhone orientation, ONNX preprocessing and output names, coordinate remapping, overlap suppression, and dataset annotations. Inference preview checks on unlabeled local photos establish that the pipeline runs; they do not establish model accuracy.

OCR unit/API tests use injected readers and do not load model weights. For four actual-model regression tests on generated title and author text, set `$env:BOOK_STORE_RUN_OCR_INTEGRATION = "1"` before running pytest. Weights must already be installed; tests do not download them. These checks verify basic four-direction reading, not accuracy on shelf photos.
