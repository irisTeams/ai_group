"""Read page geometry while the caller owns the page's native PDFium lock."""
from contextlib import closing
from ctypes import c_float, c_int
import hashlib
import math

import pypdfium2.raw as pdf


def _bounds(obj):
    bounds = obj.get_bounds()
    form = obj.container
    while form:
        bounds = form.get_matrix().on_rect(*bounds)
        form = form.container
    return bounds


def _is_diagram(path, area: float) -> bool:
    matrix = path.get_matrix()
    form = path.container
    while form:
        matrix = matrix.multiply(form.get_matrix())
        form = form.container
    x, y = c_float(), c_float()
    previous = None
    curve = []
    for i in range(pdf.FPDFPath_CountSegments(path)):
        segment = pdf.FPDFPath_GetPathSegment(path, i)
        if not segment or not pdf.FPDFPathSegment_GetPoint(segment, x, y):
            continue
        point = matrix.on_point(x.value, y.value)
        kind = pdf.FPDFPathSegment_GetType(segment)
        if kind == pdf.FPDF_SEGMENT_LINETO and previous:
            dx, dy = abs(point[0] - previous[0]), abs(point[1] - previous[1])
            if min(dx, dy) >= 3 and math.hypot(dx, dy) >= 10:
                return True
        if kind == pdf.FPDF_SEGMENT_BEZIERTO:
            curve.append(point)
            if len(curve) == 3:
                xs, ys = zip(*curve)
                width, height = max(xs) - min(xs), max(ys) - min(ys)
                if min(width, height) > 20 and width * height > area * .002:
                    return True
                curve.clear()
        previous = point
    return False


def _overlaps_text(rect, lines) -> bool:
    left, bottom, right, top = rect
    return any(left < r and right > l and bottom < t and top > b for l, b, r, t in lines)


def _page_text(page) -> tuple[str, list]:
    with closing(page.get_textpage()) as layer:
        text = layer.get_text_bounded().replace("\r\n", "\n")
        rects = [layer.get_rect(i) for i in range(layer.count_rects())]
    # Some writers paint the footer before the body. Reorder complete lines
    # only when the geometry and the extracted text have a one-to-one mapping.
    lines = text.split("\n")
    if len(lines) > 1 and len(lines) == len(rects) and not page.get_rotation():
        rows = sorted(zip(rects, lines), key=lambda pair: (-round(pair[0][3] / 3), pair[0][0]))
        text = "\n".join(line for _, line in rows)
    return text, rects


def page_layout(page, number: int) -> dict:
    text, lines = _page_text(page)
    x0, y0, x1, y1 = page.get_bbox()
    area = max(1, (x1 - x0) * (y1 - y0))
    has_content = diagram = False
    bars, small_images = [], []
    largest = 0.
    for obj in page.get_objects(filter=(pdf.FPDF_PAGEOBJ_IMAGE, pdf.FPDF_PAGEOBJ_PATH, pdf.FPDF_PAGEOBJ_SHADING)):
        has_content = True
        if obj.type == pdf.FPDF_PAGEOBJ_SHADING:
            continue
        rect = _bounds(obj)
        left, bottom, right, top = rect
        width, height = right - left, top - bottom
        if obj.type == pdf.FPDF_PAGEOBJ_IMAGE:
            visible = max(0, min(x1, right) - max(x0, left)) * max(0, min(y1, top) - max(y0, bottom))
            fraction = visible / area
            if fraction < .012 or min(width, height) < 30:
                continue
            # Compare small logos by their encoded stream without decoding
            # pixels. Large scans and figures never need a content fingerprint.
            if fraction <= .08 and pdf.FPDFImageObj_GetImageDataRaw(obj, None, 0) <= 2 * 1024 * 1024:
                small_images.append(hashlib.blake2b(obj.get_data(), digest_size=16).digest())
            else:
                largest = max(largest, fraction)
        elif not diagram and min(width, height) >= 3:
            diagram = _is_diagram(obj, area)
            if width > 12 and height > 20 and .001 < width * height / area < .25:
                fill = c_int()
                if pdf.FPDFPath_GetDrawMode(obj, fill, c_int()) and fill.value and not _overlaps_text(rect, lines):
                    bars.append((width, height))

    # Isolated filled rectangles of different sizes can be chart bars. Table
    # cell fills overlap their text and were excluded above.
    if len(bars) >= 3 and sum(w * h for w, h in bars) / area > .025:
        diagram |= len({(round(w / 5), round(h / 5)) for w, h in bars}) >= 3
    length = len(text.strip())
    required = (not length and has_content) or (length < 40 and largest > .4)
    return {"number": number, "text": text, "required": required, "blank": not length and not has_content,
            "visual": required or bool(largest) or diagram, "small_images": small_images}
