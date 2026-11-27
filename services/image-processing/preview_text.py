"""Review real detection and OCR on a few spines without running the mobile app."""

import argparse
import json
import math
import mimetypes
from pathlib import Path

from app.detector import UploadedImage, detector, load_uploaded_image
from app.ocr import text_reader


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--output", type=Path, default=Path("runs/text-review.json"))
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    uploaded = load_uploaded_image(args.image.read_bytes(), mimetypes.guess_type(args.image)[0])
    detection = detector.detect(uploaded)
    width, height = uploaded.image.size
    report = {"image": args.image.name, "detectedSpines": len(detection.regions), "results": []}
    for index, region in enumerate(detection.regions[: args.limit], 1):
        box = region.box
        corners = (
            math.floor(box.x * width),
            math.floor(box.y * height),
            min(width, math.ceil((box.x + box.width) * width)),
            min(height, math.ceil((box.y + box.height) * height)),
        )
        crop = uploaded.image.crop(corners)
        result = text_reader.read(UploadedImage(crop, b""))
        row = {"spine": index, "regionId": region.id, **result.model_dump()}
        report["results"].append(row)
        print(json.dumps(row), flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
