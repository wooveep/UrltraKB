"""A blank candidate needs positive absence evidence, not merely little dark ink."""

import pymupdf


def verified_blank(page, scale, images):
    # A reduced observation cannot establish that original marks do not exist.
    if scale < 1.5:
        return False
    for image in images:
        a, b, c, d, _, _ = image["transform"]
        a, b = a * scale / image["width"], b * scale / image["width"]
        c, d = c * scale / image["height"], d * scale / image["height"]
        width_norm, height_norm, cross = a * a + b * b, c * c + d * d, a * c + b * d
        # M maps source pixels to rendered pixels. M.T M - I must be positive
        # semidefinite: shear can lose detail despite two long edge vectors.
        if not (
            width_norm >= 1
            and height_norm >= 1
            and (width_norm - 1) * (height_norm - 1) >= cross * cross
        ):
            return False
    for path in page.get_drawings():
        for name in ("color", "fill"):
            color = path.get(name)
            if color is not None and any(component < 1 for component in color):
                return False
    # RGB avoids losing pale chromatic marks to grayscale rounding. A tolerance
    # may select candidates cheaply, but cannot itself waive necessary body.
    pixels = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB)
    samples = pixels.samples
    return samples.count(255) == len(samples)
