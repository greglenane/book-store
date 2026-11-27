"""Run real local inference and save a photo with predicted spine boxes for review."""

import argparse
import json
import mimetypes
from pathlib import Path

from PIL import ImageDraw

from app.detector import detector, load_uploaded_image


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, default=Path("runs/previews"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for path in args.images:
        uploaded = load_uploaded_image(path.read_bytes(), mimetypes.guess_type(path)[0])
        result = detector.detect(uploaded)
        annotated = uploaded.image.copy()
        draw = ImageDraw.Draw(annotated)
        width, height = annotated.size
        for index, region in enumerate(result.regions, 1):
            box = region.box
            corners = (
                box.x * width,
                box.y * height,
                (box.x + box.width) * width,
                (box.y + box.height) * height,
            )
            draw.rectangle(corners, outline="lime", width=max(2, width // 600))
            draw.text(corners[:2], f"{index}: {region.confidence:.0%}", fill="red")
        annotated.save(args.output / f"{path.stem}-detections.jpg")
        (args.output / f"{path.stem}-detections.json").write_text(
            result.model_dump_json(indent=2), encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    "image": path.name,
                    "spines": len(result.regions),
                    "processingMs": result.debug.processingMs,
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
