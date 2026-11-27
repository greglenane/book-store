# Pretrained spine detector

The default detection backend uses the Apache-2.0 [RF-DETR nano bookshelf detector by Geraldine Geoffroy](https://huggingface.co/Geraldine/rf-detr-nano-bookshelf). It was trained on bookshelf images to find individual books/spines. This project uses the stage-1 (`v1`) ONNX export, pinned to an immutable revision:

- Revision: `f0c4ef65549e70c65f1b1b97dcdc49b3640aafca`
- Upstream file: `onnx/rfdetr-nano-bookshelf.onnx`
- SHA-256: `843a3f8c182ab0e0bf787843509bf02ed7ecae79bf1e39757044b45cb19845ef`
- Download size: 115,126,645 bytes
- Local file: `rfdetr-nano-bookshelf.onnx` (ignored by Git)
- License: [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0)

Run `python download_model.py` from the service directory. The downloader verifies the checksum before installing or reusing weights. No account, API token, or paid inference service is required. All inference runs locally with ONNX Runtime's CPU provider; photos are not sent to Hugging Face.

The service applies RGB/ImageNet normalization at the export's fixed 384-pixel input resolution and matches outputs by name. The pinned dataset has two book categories; the export's third logit represents no object and is excluded from book scores. A 90-degree pass handles horizontal stacks.

Overlapping crops now run only on large photos where the initial detections have a median narrow dimension below 4% of the corresponding image dimensions, or where no books were found. This avoids generating unnecessary additional predictions on clear close-ups. Predictions touching an internal crop boundary are discarded because they may represent only a fragment of a spine; predictions at the outer photo edges are allowed.

Duplicate removal combines ordinary overlap suppression with narrow-axis alignment and containment checks. A shorter, aligned box inside a complete spine box is treated as a duplicate even when its area is too small to meet the normal overlap threshold. The actual larger prediction is retained with its original confidence; boxes and scores are not synthesized. Offset neighboring spines are preserved. Debug version suffix `dedup2` identifies this processing revision.

This processing is an initial baseline and does not guarantee one correct box per book. Angled and tightly packed shelves need further evaluation. No local accuracy score is claimed until the photos have human-reviewed labels. Reducing duplicate detections can expose missed books; the count should be reviewed against the photo rather than treated as an exact inventory.

## Configuration

- `BOOK_SPINE_BACKEND`: `onnx` (default) or `yolo` for this project's custom YOLO training workflow.
- `BOOK_SPINE_MODEL_PATH`: override the selected backend's local model path.
- `BOOK_SPINE_CONFIDENCE`: minimum score; default is `0.5` for ONNX and `0.25` for YOLO.
- `BOOK_SPINE_TILING`: `1` (default) or `0` to disable overlapping crops for ONNX.
- `BOOK_SPINE_MODEL_VERSION`: custom YOLO model version label. Pretrained ONNX responses identify the fixed upstream revision.

`python preview_detections.py path/to/shelf.jpg` saves an annotated photo and detection JSON under the ignored `runs/previews/` directory for visual review. These are predicted boxes, not ground-truth training labels.

## Local English OCR models

Text reading uses [EasyOCR 1.7.2](https://github.com/JaidedAI/EasyOCR/tree/v1.7.2) (Apache-2.0 code). `python download_ocr_models.py` installs/verifies its standard CRAFT text detector (`craft_mlt_25k.pth`) and English second-generation recognizer (`english_g2.pth`) under ignored `models/ocr/`. These are separate from the bookshelf object detector. EasyOCR's installed model configuration supplies download URLs and integrity checks. Runtime loading has downloads disabled, so a missing or corrupt model produces a setup error rather than a network download during a phone request.

All text inference remains local. See the service README for crop handling, confidence filtering, rotation selection, limitations, and real-model test instructions. The historical native ML Kit module is not part of the active mobile flow.
