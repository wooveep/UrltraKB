"""Conservative light-OCR limits from actual line geometry; no invented structure."""


def structural_gaps(lines):
    gaps, boxes = [], []
    for line in lines:
        text = line.get("text", "")
        if any(c in text for c in "∑∫√≤≥≠±→∂") or ("=" in text and any(c in text for c in "/^")):
            gaps.append("The light OCR profile does not verify formula structure")
        polygon = line.get("polygon")
        if polygon and len(polygon) >= 4:
            xs, ys = [p[0] for p in polygon], [p[1] for p in polygon]
            boxes.append((min(xs), min(ys), max(xs), max(ys)))
    parallel = sum(
        abs((a[1] + a[3]) / 2 - (b[1] + b[3]) / 2) < min(a[3] - a[1], b[3] - b[1]) / 2
        and b[0] - a[2] > max(a[3] - a[1], b[3] - b[1])
        for a in boxes
        for b in boxes
        if a[0] < b[0]
    )
    if parallel >= 2:
        gaps.append("The light OCR profile does not verify table columns or reading order")
    return tuple(dict.fromkeys(gaps))
