import tempfile
import unittest
from pathlib import Path

from validate_dataset import validate_dataset


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        for split in ("train", "val"):
            (self.root / "images" / split).mkdir(parents=True)
            (self.root / "labels" / split).mkdir(parents=True)
            # Validation checks annotations; decoding is handled by the trainer.
            (self.root / "images" / split / "shelf.jpeg").touch()
            self.write_label(split, "0 0.5 0.5 0.1 0.8\n")

    def write_label(self, split, content):
        (self.root / "labels" / split / "shelf.txt").write_text(content, encoding="utf-8")

    def test_valid_dataset_has_counts_for_both_splits(self):
        counts, errors = validate_dataset(self.root)
        self.assertEqual(errors, [])
        self.assertEqual(counts["train"], {"images": 1, "labels": 1, "spines": 1})
        self.assertEqual(counts["val"]["spines"], 1)

    def test_missing_annotation_is_reported(self):
        (self.root / "labels" / "train" / "shelf.txt").unlink()
        _, errors = validate_dataset(self.root)
        self.assertTrue(any("missing label shelf.txt" in error for error in errors))

    def test_invalid_boxes_and_classes_are_rejected(self):
        for content in (
            "1 0.5 0.5 0.1 0.8",
            "0 nan 0.5 0.1 0.8",
            "0 0.95 0.5 0.5 0.8",
            "0 0.5 0.5 0 0.8",
            "bad label",
        ):
            with self.subTest(content=content):
                self.write_label("train", content)
                counts, errors = validate_dataset(self.root)
                self.assertEqual(counts["train"]["spines"], 0)
                self.assertTrue(any("shelf.txt:1" in error for error in errors))

    def test_all_negative_validation_split_is_not_sufficient(self):
        self.write_label("val", "")
        _, errors = validate_dataset(self.root)
        self.assertIn("val: no valid book-spine boxes found", errors)

    def test_negative_examples_are_allowed_alongside_positive_examples(self):
        (self.root / "images" / "train" / "empty.jpg").touch()
        (self.root / "labels" / "train" / "empty.txt").touch()
        counts, errors = validate_dataset(self.root)
        self.assertEqual(errors, [])
        self.assertEqual(counts["train"], {"images": 2, "labels": 2, "spines": 1})


if __name__ == "__main__":
    unittest.main()
