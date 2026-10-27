"""Conservative W/w recovery from original glyphs and the pinned CTC decoder.

No expected words, codes or document context enter this implementation. Missing
correspondence or conflicting witnesses leave the original character unchanged.
"""

from math import isfinite
from statistics import median
from typing import Any

LETTER_CASE_POLICY: dict[str, Any] = {
    "id": "pixel-ctc-w-case-v2",
    "base_threshold_order": [128, 64, 192],
    "grayscale_thresholds": [64, 128, 192],
    "maximum_peak_distance_pixels": 3,
    "minimum_uppercase_alternative_probability": 0.005,
    "minimum_uppercase_anchors": 2,
    "minimum_lowercase_anchors": 4,
    "uppercase_anchors": "ABCDEFGHIKLMNOPRSTUVXYZ0123456789",
    "lowercase_anchors": "acemnorsuvxz",
    "minimum_anchor_height_gap": 3,
    "maximum_anchor_height_distance": 2,
    "maximum_cap_height_distance": 1.5,
    "maximum_baseline_distance": 2,
}


class CpuLetterCase:
    def __init__(self, policy: dict[str, Any]) -> None:
        if policy != LETTER_CASE_POLICY:
            raise ValueError("CPU letter-case policy differs from this implementation")

    def measure(self, image: Any, prediction: Any, row: dict[str, Any], decoder: Any) -> dict:
        """Observe one original crop; never replace text while the decoder is running."""
        try:
            return self._measure(image, prediction, row, decoder)
        except (KeyError, TypeError, ValueError, IndexError, AttributeError, ArithmeticError):
            return {"status": "unchanged", "changes": [], "reason": "case witnesses unavailable"}

    def _measure(self, image: Any, prediction: Any, row: dict[str, Any], decoder: Any) -> dict:
        import cv2
        import numpy as np

        policy = LETTER_CASE_POLICY
        original = row["original"]
        unchanged = {"status": "unchanged", "changes": [], "reason": "case not established"}
        if not original.isascii() or row["ctc_literal"] != original:
            return unchanged
        chars = [(i, char) for i, char in enumerate(original) if not char.isspace()]
        winners = prediction.argmax(axis=1).tolist()
        positions = [
            i
            for i, token in enumerate(winners)
            if token and (i == 0 or token != winners[i - 1]) and decoder.character[token] != " "
        ]
        if len(positions) != len(chars) or len(row["ctc_peak_x"]) != len(chars):
            return unchanged
        if any(not isfinite(float(x)) for x in row["ctc_peak_x"]):
            return unchanged
        selected = None
        for threshold in policy["base_threshold_order"]:
            mask = next(m for m in row["measurements"] if m["threshold"] == threshold)
            if len(mask["runs"]) != len(chars):
                continue
            if any(
                max(left - x, 0, x - right) > policy["maximum_peak_distance_pixels"]
                for (left, right), x in zip(mask["runs"], row["ctc_peak_x"])
            ):
                continue
            selected = mask
            break
        if selected is None:
            return unchanged
        upper = [j for j, (_, c) in enumerate(chars) if c in policy["uppercase_anchors"]]
        lower = [j for j, (_, c) in enumerate(chars) if c in policy["lowercase_anchors"]]
        if (
            len(upper) < policy["minimum_uppercase_anchors"]
            or len(lower) < policy["minimum_lowercase_anchors"]
        ):
            return unchanged
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        measurements = []
        for threshold in policy["grayscale_thresholds"]:
            boxes = []
            for left, right in selected["runs"]:
                ys = np.flatnonzero((gray[:, left:right] < threshold).any(axis=1))
                if len(ys) == 0:
                    return unchanged
                boxes.append(
                    {"height": int(ys[-1] - ys[0] + 1), "top": int(ys[0]), "bottom": int(ys[-1])}
                )
            cap_height = median(boxes[j]["height"] for j in upper)
            x_height = median(boxes[j]["height"] for j in lower)
            baseline = median(boxes[j]["bottom"] for j in upper + lower)
            if cap_height - x_height < policy["minimum_anchor_height_gap"]:
                return unchanged
            # A line may contain larger lowercase words. Their x-height can equal
            # the surrounding capitals, so medians alone cannot establish case.
            if (
                any(
                    abs(boxes[j]["height"] - cap_height) > policy["maximum_anchor_height_distance"]
                    for j in upper
                )
                or any(
                    abs(boxes[j]["height"] - x_height) > policy["maximum_anchor_height_distance"]
                    for j in lower
                )
                or any(
                    abs(boxes[j]["bottom"] - baseline) > policy["maximum_baseline_distance"]
                    for j in upper + lower
                )
            ):
                return {
                    "status": "unchanged",
                    "changes": [],
                    "reason": "case anchors have inconsistent heights or baselines",
                }
            measurements.append(
                {
                    "threshold": threshold,
                    "cap_height": cap_height,
                    "x_height": x_height,
                    "baseline": baseline,
                    "boxes": boxes,
                }
            )
        changes = []
        for j, (position, character) in enumerate(chars):
            if character != "w":
                continue
            frame = positions[j]
            probability = float(prediction[frame, decoder.dict["W"]])
            original_probability = float(prediction[frame, decoder.dict["w"]])
            if not all(isfinite(p) and 0 <= p <= 1 for p in (probability, original_probability)):
                continue
            alternatives = np.argsort(prediction[frame])[-5:]
            if (
                probability < policy["minimum_uppercase_alternative_probability"]
                or decoder.dict["W"] not in alternatives
            ):
                continue
            if not all(
                abs(m["boxes"][j]["height"] - m["cap_height"])
                <= policy["maximum_cap_height_distance"]
                and m["boxes"][j]["height"] - m["x_height"] >= policy["minimum_anchor_height_gap"]
                and abs(m["boxes"][j]["bottom"] - m["baseline"])
                <= policy["maximum_baseline_distance"]
                for m in measurements
            ):
                continue
            changes.append(
                {
                    "nonspace_index": j,
                    "original_character_index": position,
                    "from": "w",
                    "to": "W",
                    "W_probability": probability,
                    "w_probability": original_probability,
                    "base_threshold": selected["threshold"],
                    "pixel_bounds": selected["runs"][j],
                    "ctc_peak_x": row["ctc_peak_x"][j],
                    "upper_anchors": [
                        {"character": chars[k][1], "nonspace_index": k} for k in upper
                    ],
                    "lower_anchors": [
                        {"character": chars[k][1], "nonspace_index": k} for k in lower
                    ],
                    "measurements": [
                        {
                            **{k: v for k, v in m.items() if k != "boxes"},
                            "glyph": m["boxes"][j],
                            "upper_anchor_heights": [m["boxes"][k]["height"] for k in upper],
                            "lower_anchor_heights": [m["boxes"][k]["height"] for k in lower],
                        }
                        for m in measurements
                    ],
                }
            )
        return {
            "status": "applied" if changes else "unchanged",
            "changes": changes,
            "reason": "CTC alternative and original cap-height pixels"
            if changes
            else "case not established",
        }

    def apply(self, readable: str, original: str, witness: dict | None) -> tuple[str, dict]:
        unchanged = {"status": "unchanged", "changes": [], "reason": "case witnesses unavailable"}
        if witness is None or "".join(readable.split()) != "".join(original.split()):
            return readable, unchanged
        changes = {change["nonspace_index"]: change for change in witness["changes"]}
        result, ordinal = [], 0
        for char in readable:
            if not char.isspace():
                change = changes.get(ordinal)
                if change is not None:
                    if char != change["from"] or change["to"] != "W":
                        return readable, unchanged
                    char = change["to"]
                ordinal += 1
            result.append(char)
        return "".join(result), witness
