"""Check the one-class YOLO dataset before downloading or training a model."""

import argparse
import math
from pathlib import Path


DEFAULT_ROOT = Path(__file__).resolve().parent / "datasets" / "book-spines"
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


def validate_dataset(root: Path) -> tuple[dict[str, dict[str, int]], list[str]]:
    counts = {}
    errors = []
    for split in ("train", "val"):
        images = sorted(
            path
            for path in (root / "images" / split).glob("*")
            if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
        )
        counts[split] = {"images": len(images), "labels": 0, "spines": 0}
        if not images:
            errors.append(f"{split}: no images found")

        for image in images:
            label = root / "labels" / split / f"{image.stem}.txt"
            if not label.is_file():
                errors.append(f"{split}/{image.name}: missing label {label.name}")
                continue
            counts[split]["labels"] += 1
            # An empty label is a valid explicitly annotated negative example.
            for number, line in enumerate(label.read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    fields = line.split()
                    if len(fields) != 5 or fields[0] != "0":
                        raise ValueError
                    x, y, width, height = map(float, fields[1:])
                    if not all(math.isfinite(value) for value in (x, y, width, height)):
                        raise ValueError
                    if not (0 <= x <= 1 and 0 <= y <= 1 and 0 < width <= 1 and 0 < height <= 1):
                        raise ValueError
                    tolerance = 1e-6
                    if (
                        x - width / 2 < -tolerance
                        or x + width / 2 > 1 + tolerance
                        or y - height / 2 < -tolerance
                        or y + height / 2 > 1 + tolerance
                    ):
                        raise ValueError
                except ValueError:
                    errors.append(
                        f"{split}/{label.name}:{number}: expected class 0 and a normalized box inside the image"
                    )
                    continue
                counts[split]["spines"] += 1

        if not counts[split]["spines"]:
            errors.append(f"{split}: no valid book-spine boxes found")

    return counts, errors


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    args = parser.parse_args()
    counts, errors = validate_dataset(args.root)
    for split, count in counts.items():
        print(
            f"{split}: {count['images']} images, {count['labels']} labels, {count['spines']} spine boxes"
        )
    if errors:
        raise SystemExit("Dataset is not ready:\n" + "\n".join(errors))
    print("Dataset is ready for training.")


if __name__ == "__main__":
    main()
