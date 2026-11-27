"""Install EasyOCR's English reader weights once for offline local text recognition."""

from app.ocr import MODEL_DIRECTORY


def main() -> None:
    import easyocr
    import torch

    torch.set_num_threads(2)
    MODEL_DIRECTORY.mkdir(parents=True, exist_ok=True)
    print("Installing/verifying local English OCR models...", flush=True)
    easyocr.Reader(
        ["en"],
        gpu=False,
        model_storage_directory=str(MODEL_DIRECTORY),
        user_network_directory=str(MODEL_DIRECTORY / "user_network"),
        download_enabled=True,
        verbose=False,
    )
    print(f"OCR models ready: {MODEL_DIRECTORY}", flush=True)


if __name__ == "__main__":
    main()
