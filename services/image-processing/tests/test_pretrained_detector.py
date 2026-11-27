from io import BytesIO
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from app.detector import (
    DetectorUnavailableError,
    PretrainedSpineDetector,
    UploadedImage,
    decode_spine_boxes,
    load_uploaded_image,
    needs_spine_tiles,
    suppress_duplicate_boxes,
)


def test_rotated_tile_coordinates_map_back_to_full_image():
    result = decode_spine_boxes([[0.3, 0.4, 0.2, 0.1]], [0.9], 200, 100, 20, 30, 90)
    assert result[0][0] == pytest.approx([130, 50, 150, 70])


def test_decoder_discards_low_confidence_invalid_and_empty_boxes():
    boxes = [[0.5, 0.5, 0.1, 0.8], [np.nan, 0.5, 0.1, 0.8], [0.5, 0.5, 0, 0.8]]
    assert decode_spine_boxes(boxes, [0.1, 0.9, 0.9], 200, 100) == []


def test_overlapping_predictions_keep_higher_confidence_and_separate_books():
    candidates = [([0, 0, 10, 100], 0.7), ([1, 0, 11, 100], 0.95), ([20, 0, 30, 100], 0.8)]
    assert suppress_duplicate_boxes(candidates) == [candidates[1], candidates[2]]


def test_iphone_exif_orientation_is_applied_before_detection():
    image = Image.new("RGB", (20, 10), "white")
    exif = image.getexif()
    exif[274] = 6
    buffer = BytesIO()
    image.save(buffer, format="JPEG", exif=exif)
    uploaded = load_uploaded_image(buffer.getvalue(), "image/jpeg")
    assert uploaded.image.size == (10, 20)


def test_missing_pretrained_weights_has_setup_instruction(tmp_path):
    detector = PretrainedSpineDetector(tmp_path / "missing.onnx")
    with pytest.raises(DetectorUnavailableError, match="download_model.py"):
        detector._load_model()


def test_onnx_outputs_are_matched_by_name_and_input_is_normalized():
    class Session:
        def get_inputs(self):
            return [SimpleNamespace(name="input")]

        def get_outputs(self):
            return [SimpleNamespace(name="labels"), SimpleNamespace(name="dets")]

        def run(self, _names, inputs):
            tensor = inputs["input"]
            assert tensor.shape == (1, 3, 384, 384)
            assert tensor.dtype == np.float32
            np.testing.assert_allclose(
                tensor[0, :, 0, 0],
                np.array([0.515 / 0.229, 0.544 / 0.224, 0.594 / 0.225]),
                rtol=1e-5,
            )
            return [np.array([[[5.0, -5.0, -5.0]]]), np.array([[[0.5, 0.5, 0.2, 0.8]]])]

    detector = PretrainedSpineDetector()
    detector._session = Session()
    boxes, scores = detector._predict(Image.new("RGB", (200, 100), "white"))
    np.testing.assert_allclose(boxes, [[0.5, 0.5, 0.2, 0.8]])
    assert scores[0] > 0.99


def test_detect_returns_normalized_regions_and_provenance():
    detector = PretrainedSpineDetector()
    detector.tiling = False
    detector._predict = lambda _image: (np.array([[0.5, 0.5, 0.2, 0.8]]), np.array([0.9]))
    result = detector.detect(UploadedImage(Image.new("RGB", (200, 100)), b""))
    assert result.image.width == 200
    assert len(result.regions) == 2  # Distinct vertical and horizontal hypotheses.
    assert result.regions[0].box.x == pytest.approx(0.4)
    assert result.debug.model == "rfdetr-nano-bookshelf"
    assert result.debug.modelVersion == "Geraldine-v1-f0c4ef65-dedup2"


def test_shorter_boxes_inside_one_vertical_spine_are_removed():
    full = ([0, 0, 10, 100], 0.7)
    fragments = [([0, 0, 10, 35], 0.99), ([0, 60, 10, 100], 0.98)]
    assert suppress_duplicate_boxes([*fragments, full]) == [full]


def test_contained_horizontal_spine_fragment_is_removed():
    full = ([0, 0, 100, 10], 0.8)
    fragment = ([20, 1, 45, 10], 0.95)
    assert suppress_duplicate_boxes([fragment, full]) == [full]


def test_neighboring_vertical_spines_with_some_overlap_remain_separate():
    candidates = [([0, 0, 10, 100], 0.95), ([7, 5, 17, 105], 0.9)]
    assert suppress_duplicate_boxes(candidates) == candidates


def test_neighboring_horizontal_spines_with_some_overlap_remain_separate():
    candidates = [([0, 0, 100, 10], 0.95), ([5, 7, 105, 17], 0.9)]
    assert suppress_duplicate_boxes(candidates) == candidates


def test_large_box_spanning_multiple_books_does_not_swallow_narrow_spines():
    candidates = [([0, 0, 40, 100], 0.95), ([0, 0, 10, 100], 0.9), ([20, 0, 30, 100], 0.8)]
    assert suppress_duplicate_boxes(candidates) == candidates


def test_artificial_tile_edge_fragments_are_rejected_but_photo_edges_are_allowed():
    boxes = [[0.02, 0.5, 0.08, 0.8]]
    assert decode_spine_boxes(boxes, [0.9], 200, 100)
    assert not decode_spine_boxes(boxes, [0.9], 200, 100, exclude_edges=(True, False, False, False))
    # Edge tests happen after mapping a rotated prediction back into its crop.
    assert not decode_spine_boxes(
        [[0.5, 0.98, 0.8, 0.08]],
        [0.9],
        200,
        100,
        rotation=90,
        exclude_edges=(True, False, False, False),
    )


def test_tiles_are_requested_for_small_spines_but_not_clear_closeups():
    assert needs_spine_tiles([([0, 0, 30, 1500], 0.9)], 3000, 2000)
    assert not needs_spine_tiles([([0, 0, 200, 1500], 0.9)], 3000, 2000)
    assert not needs_spine_tiles([], 1000, 800)


def test_fourteen_clear_books_do_not_trigger_extra_crop_passes():
    detector = PretrainedSpineDetector()
    calls = []

    def predict(image):
        calls.append(image.size)
        if len(calls) == 1:
            return np.array([[(i + 0.5) / 14, 0.5, 0.055, 0.6] for i in range(14)]), np.full(
                14, 0.9
            )
        return np.empty((0, 4)), np.empty(0)

    detector._predict = predict
    result = detector.detect(UploadedImage(Image.new("RGB", (3000, 2000)), b""))
    assert len(result.regions) == 14
    assert len(calls) == 2


def test_background_logit_is_not_treated_as_book_confidence():
    class BackgroundSession:
        def get_inputs(self):
            return [SimpleNamespace(name="input")]

        def get_outputs(self):
            return [SimpleNamespace(name="dets"), SimpleNamespace(name="labels")]

        def run(self, _names, _inputs):
            return [np.array([[[0.5, 0.5, 0.2, 0.8]]]), np.array([[[-8.0, -8.0, 8.0]]])]

    detector = PretrainedSpineDetector()
    detector._session = BackgroundSession()
    _, scores = detector._predict(Image.new("RGB", (100, 100)))
    assert scores[0] < 0.01
