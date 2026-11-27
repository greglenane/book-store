"""Download the pinned, Apache-2.0 pretrained bookshelf detector for local CPU inference."""

import hashlib
from pathlib import Path
from urllib.request import urlopen


MODEL_REVISION = "f0c4ef65549e70c65f1b1b97dcdc49b3640aafca"
MODEL_SHA256 = "843a3f8c182ab0e0bf787843509bf02ed7ecae79bf1e39757044b45cb19845ef"
MODEL_URL = (
    "https://huggingface.co/Geraldine/rf-detr-nano-bookshelf/resolve/"
    f"{MODEL_REVISION}/onnx/rfdetr-nano-bookshelf.onnx"
)
MODEL_PATH = Path(__file__).resolve().parent / "models" / "rfdetr-nano-bookshelf.onnx"


def checksum(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def main() -> None:
    if MODEL_PATH.exists() and checksum(MODEL_PATH) == MODEL_SHA256:
        print(f"Verified existing model: {MODEL_PATH}")
        return

    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = MODEL_PATH.with_suffix(".download")
    try:
        print("Downloading pretrained bookshelf detector (about 115 MB)...", flush=True)
        with urlopen(MODEL_URL, timeout=60) as response, temporary.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
        if checksum(temporary) != MODEL_SHA256:
            raise SystemExit("Model checksum mismatch; the downloaded file was not installed.")
        temporary.replace(MODEL_PATH)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Verified model saved to {MODEL_PATH}")


if __name__ == "__main__":
    main()
