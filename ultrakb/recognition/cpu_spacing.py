"""Conservative pixel/CTC whitespace recovery for the pinned CPU recognizer.

This source also runs beside cpu_worker.py with the optional interpreter. Only
whitespace can be proposed; raw model text and each accepted boundary survive.
"""

import hashlib
import math
import re
from statistics import median
from typing import Any

SPACING_POLICY: dict[str, Any] = {
    "id": "pixel-ctc-whitespace-v2",
    "grayscale_thresholds": [64, 128, 192],
    "minimum_gap_median_ratio": 2.5,
    "minimum_ctc_space_probability": 0.02,
    "maximum_peak_distance_crop_heights": 0.5,
    "minimum_nonwhitespace_characters": 8,
    "line_gap_cluster": {
        "minimum_ctc_space_probability": 0.2,
        "maximum_ctc_intra_word_probability": 0.02,
        "minimum_existing_space_anchors": 2,
        "minimum_intra_word_boundaries": 8,
        "minimum_gap_separation_pixels": 2,
    },
}


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _valid_geometry(row: dict[str, Any], count: int) -> bool:
    """Missing or malformed witnesses never satisfy an empty conjunction."""
    try:
        width, height = row["crop_width"], row["crop_height"]
        masks = row["measurements"]
        if not (_finite(width) and width > 0 and _finite(height) and height > 0):
            return False
        if not isinstance(masks, list) or [m["threshold"] for m in masks] != [64, 128, 192]:
            return False
        if len(row["ctc_peak_x"]) != count or len(row["ctc_space_probabilities"]) != count - 1:
            return False
        if any(not _finite(x) or not 0 <= x <= width for x in row["ctc_peak_x"]):
            return False
        if any(not _finite(p) or not 0 <= p <= 1 for p in row["ctc_space_probabilities"]):
            return False
        tolerance = height * SPACING_POLICY["maximum_peak_distance_crop_heights"]
        for mask in masks:
            runs, gaps = mask["runs"], mask["gaps"]
            if len(runs) != count or len(gaps) != count - 1:
                return False
            for j, run in enumerate(runs):
                if len(run) != 2 or any(not _finite(x) for x in run):
                    return False
                if not 0 <= run[0] < run[1] <= width:
                    return False
                if not run[0] - tolerance <= row["ctc_peak_x"][j] <= run[1] + tolerance:
                    return False
                if j and (
                    not _finite(gaps[j - 1])
                    or gaps[j - 1] <= 0
                    or gaps[j - 1] != run[0] - runs[j - 1][1]
                ):
                    return False
        return True
    except (KeyError, TypeError, ValueError, IndexError):
        return False


def _relative_gap_cluster(
    row: dict[str, Any], chars: list[tuple[int, str]]
) -> dict[str, Any] | None:
    """Require two observed spaces and disjoint pixel gaps across all three masks."""
    policy = SPACING_POLICY["line_gap_cluster"]
    pairs = list(zip(chars, chars[1:]))
    strong = [
        j
        for j, probability in enumerate(row["ctc_space_probabilities"])
        if probability >= policy["minimum_ctc_space_probability"]
    ]
    anchors = [j for j in strong if pairs[j][1][0] != pairs[j][0][0] + 1]
    within_words = [
        j
        for j, probability in enumerate(row["ctc_space_probabilities"])
        if probability <= policy["maximum_ctc_intra_word_probability"]
        and pairs[j][1][0] == pairs[j][0][0] + 1
    ]
    if (
        len(anchors) < policy["minimum_existing_space_anchors"]
        or len(within_words) < policy["minimum_intra_word_boundaries"]
    ):
        return None
    measurements = []
    for mask in row["measurements"]:
        largest_within_word_gap = max(mask["gaps"][j] for j in within_words)
        smallest_space_gap = min(mask["gaps"][j] for j in strong)
        if smallest_space_gap < largest_within_word_gap + policy["minimum_gap_separation_pixels"]:
            return None
        measurements.append(
            {
                "threshold": mask["threshold"],
                "maximum_intra_word_gap": largest_within_word_gap,
                "minimum_space_gap": smallest_space_gap,
            }
        )
    return {
        "boundary_indices": strong,
        "existing_space_anchor_indices": anchors,
        "intra_word_boundary_count": len(within_words),
        "measurements": measurements,
    }


def _propose(row: dict[str, Any]) -> dict[str, Any]:
    text = row["original"]
    chars = [(i, value) for i, value in enumerate(text) if not value.isspace()]
    result: dict[str, Any] = {"text": text, "status": "unchanged", "insertions": []}
    if (
        not re.fullmatch(r"[\x20-\x7e]+", text)
        or len(chars) < SPACING_POLICY["minimum_nonwhitespace_characters"]
    ):
        return {**result, "reason": "unsupported character set or length"}
    if row.get("ctc_literal") != text or not _valid_geometry(row, len(chars)):
        return {**result, "reason": "pixel/CTC character correspondence not established"}
    relative = _relative_gap_cluster(row, chars)
    insertions: list[dict[str, Any]] = []
    for j, ((left_index, left), (right_index, right)) in enumerate(zip(chars, chars[1:])):
        if right_index != left_index + 1:
            continue  # Existing whitespace is never removed or rewritten.
        if not (
            re.fullmatch(r"[A-Za-z0-9]", right) and re.fullmatch(r"[A-Za-z0-9.?!;:)\"']", left)
        ):
            continue
        if row["ctc_space_probabilities"][j] < SPACING_POLICY["minimum_ctc_space_probability"]:
            continue
        median_gap_matches = all(
            m["gaps"][j] >= SPACING_POLICY["minimum_gap_median_ratio"] * median(m["gaps"])
            for m in row["measurements"]
        )
        if not median_gap_matches and (relative is None or j not in relative["boundary_indices"]):
            continue
        insertions.append(
            {
                "after_character": left_index,
                "left": left,
                "right": right,
                "ctc_space_probability": row["ctc_space_probabilities"][j],
                "pixel_gaps": [
                    {
                        "threshold": m["threshold"],
                        "gap": m["gaps"][j],
                        "median_gap": median(m["gaps"]),
                    }
                    for m in row["measurements"]
                ],
                **({"relative_gap_cluster": relative} if not median_gap_matches else {}),
            }
        )
    positions = {item["after_character"] for item in insertions}
    candidate = "".join(char + (" " if i in positions else "") for i, char in enumerate(text))
    if "".join(candidate.split()) != "".join(text.split()):
        return {**result, "reason": "non-whitespace preservation failed"}
    return {
        "text": candidate,
        "insertions": insertions,
        "status": "applied" if insertions else "unchanged",
        "reason": "pixel and CTC agreement" if insertions else "no missing separator established",
    }


class CpuWordSpacing:
    """Own the pinned upstream hooks and bind witnesses to physical line ordinals."""

    def __init__(self, engine: Any, policy: dict[str, Any], *, letter_case: Any = None) -> None:
        if policy != SPACING_POLICY:
            raise ValueError("CPU whitespace policy differs from this implementation")
        self.engine = engine
        self.letter_case = letter_case
        self._recognize = engine.get_rec_res
        self._finalize = engine.get_final_res
        self._normalize = engine.text_rec.resize_norm_img
        self._decode = engine.text_rec.postprocess_op
        self._crop_ids: dict[int, int | None] = {}
        self._pending: list[tuple[int | None, Any, Any]] = []
        self._rows: dict[int, dict[str, Any]] = {}
        self._final_rows: list[dict[str, Any]] = []
        engine.get_rec_res = self._recognize_lines
        engine.get_final_res = self._finish
        engine.text_rec.resize_norm_img = self._normalize_crop
        engine.text_rec.postprocess_op = self._decode_batch

    def _recognize_lines(self, crops: Any) -> Any:
        self._rows.clear()
        self._final_rows.clear()
        self._pending.clear()
        self._crop_ids.clear()
        for index, crop in enumerate(crops):
            key = id(crop)
            self._crop_ids[key] = None if key in self._crop_ids else index
        return self._recognize(crops)

    def _normalize_crop(self, image: Any, ratio: float) -> Any:
        normalized = self._normalize(image, ratio)
        self._pending.append((self._crop_ids.get(id(image)), image, normalized.shape))
        return normalized

    def _decode_batch(self, predictions: Any, *args: Any, **kwargs: Any) -> Any:
        decoded = self._decode(predictions, *args, **kwargs)
        try:
            if len(predictions) != len(self._pending):
                return decoded
            for index, prediction in enumerate(predictions):
                ordinal, image, shape = self._pending[index]
                if ordinal is None:
                    continue
                row = self._measure(image, shape, prediction, decoded[0][index][0])
                if self.letter_case is not None:
                    row["letter_case"] = self.letter_case.measure(
                        image, prediction, row, self._decode
                    )
                row["proposal"] = _propose(row)
                row["recognition_index"] = ordinal
                self._rows[ordinal] = row
        except (KeyError, TypeError, ValueError, IndexError, AttributeError, ArithmeticError):
            # Only spacing instrumentation failed; the original decoder remains authoritative.
            self._rows.clear()
        finally:
            self._pending.clear()
        return decoded

    def _measure(self, image: Any, shape: Any, prediction: Any, original: str) -> dict[str, Any]:
        import cv2
        import numpy as np

        height, width = image.shape[:2]
        winners = prediction.argmax(axis=1).tolist()
        positions = [
            i for i, token in enumerate(winners) if token and (i == 0 or token != winners[i - 1])
        ]
        space_index = self._decode.dict[" "]
        literal = "".join(self._decode.character[winners[i]] for i in positions)
        char_positions = [i for i in positions if winners[i] != space_index]
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        masks = []
        for threshold in SPACING_POLICY["grayscale_thresholds"]:
            occupied = (gray < threshold).any(axis=0)
            boundaries = np.flatnonzero(np.diff(np.r_[False, occupied, False])).tolist()
            runs = list(zip(boundaries[::2], boundaries[1::2]))
            masks.append(
                {
                    "threshold": threshold,
                    "runs": runs,
                    "gaps": [runs[i + 1][0] - runs[i][1] for i in range(len(runs) - 1)],
                }
            )
        valid_width = min(shape[2], math.ceil(shape[1] * width / height))
        return {
            "original": original,
            "ctc_literal": literal,
            "crop_width": width,
            "crop_height": height,
            "crop_pixels_sha256": hashlib.sha256(image.tobytes()).hexdigest(),
            "measurements": masks,
            "ctc_peak_x": [
                (i + 0.5) * shape[2] / len(winners) * width / valid_width for i in char_positions
            ],
            "ctc_space_probabilities": [
                float(prediction[left + 1 : right, space_index].max()) if right > left + 1 else 0
                for left, right in zip(char_positions, char_positions[1:])
            ],
        }

    def _finish(self, image: Any, detection: Any, classification: Any, recognition: Any) -> Any:
        import numpy as np

        result = self._finalize(image, detection, classification, recognition)
        self._final_rows.clear()
        if detection.boxes is None or recognition.txts is None or result.txts is None:
            return result
        kept = [
            i
            for i, score in enumerate(recognition.scores)
            if float(score) >= self.engine.text_score
        ]
        if len(kept) != len(result.txts):
            return result
        rows = []
        for final_index, ordinal in enumerate(kept):
            if result.txts[final_index] != recognition.txts[ordinal] or not np.array_equal(
                result.boxes[final_index], detection.boxes[ordinal]
            ):
                return result
            witness = self._rows.get(ordinal)
            if witness is None or witness["original"] != result.txts[final_index]:
                rows.append({"original": result.txts[final_index], "recognition_index": ordinal})
            else:
                rows.append(witness)
        self._final_rows = rows
        return result

    def line(self, index: int, original: str) -> tuple[str, dict[str, Any]]:
        """Return text plus durable witnesses for this exact finalized physical row."""
        if index >= len(self._final_rows) or self._final_rows[index]["original"] != original:
            return original, {
                "status": "unchanged",
                "reason": "final physical line correspondence not established",
            }
        row = self._final_rows[index]
        proposal = row.get("proposal")
        if proposal is None:
            return original, {
                "status": "unchanged",
                "reason": "crop/CTC witness unavailable",
                "recognition_index": row["recognition_index"],
            }
        return proposal["text"], {
            **{k: v for k, v in proposal.items() if k != "text"},
            "recognition_index": row["recognition_index"],
            "crop_pixels_sha256": row["crop_pixels_sha256"],
            "crop_width": row["crop_width"],
            "crop_height": row["crop_height"],
        }

    def case_line(self, index: int, original: str, readable: str) -> tuple[str, dict]:
        """Use the same finalized physical-row binding for optional letter-case evidence."""
        if (
            self.letter_case is None
            or index >= len(self._final_rows)
            or self._final_rows[index]["original"] != original
        ):
            return readable, {
                "status": "unchanged",
                "changes": [],
                "reason": "case row not established",
            }
        return self.letter_case.apply(
            readable, original, self._final_rows[index].get("letter_case")
        )
