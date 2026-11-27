from pathlib import Path

from validate_dataset import validate_dataset


ROOT = Path(__file__).resolve().parent
DATASET = ROOT / "datasets" / "book-spines" / "dataset.yaml"
OUTPUT_MODEL = ROOT / "models" / "book-spine-detector.pt"


def main() -> None:
    if not DATASET.exists():
        raise SystemExit(f"Dataset config not found: {DATASET}")

    _, errors = validate_dataset(DATASET.parent)
    if errors:
        raise SystemExit("Label the dataset before training:\n" + "\n".join(errors))

    from ultralytics import YOLO
    import yaml

    # YOLO otherwise resolves a relative `path` against its global datasets directory.
    config = yaml.safe_load(DATASET.read_text(encoding="utf-8"))
    config["path"] = str(DATASET.parent.resolve())
    resolved_dataset = ROOT / "runs" / "book-spines.dataset.yaml"
    resolved_dataset.parent.mkdir(parents=True, exist_ok=True)
    resolved_dataset.write_text(yaml.safe_dump(config), encoding="utf-8")

    model = YOLO("yolov8n.pt")
    results = model.train(
        data=str(resolved_dataset),
        epochs=75,
        imgsz=960,
        project=str(ROOT / "runs"),
        name="book-spine-detector",
        exist_ok=True,
    )

    best_weights = Path(results.save_dir) / "weights" / "best.pt"
    OUTPUT_MODEL.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_MODEL.write_bytes(best_weights.read_bytes())
    print(f"Saved detector weights to {OUTPUT_MODEL}")


if __name__ == "__main__":
    main()
