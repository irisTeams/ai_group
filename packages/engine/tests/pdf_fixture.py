"""Small, deterministic PDF documents built independently of the parser under test."""
from collections.abc import Iterable
import zlib


def text_at(text: str, x: int = 50, y: int = 790) -> str:
    font, encoding = ("F", "ascii") if text.isascii() else ("CN", "utf-16-be")
    lines = " T* ".join(f"<{line.encode(encoding).hex()}> Tj" for line in text.splitlines())
    return f"BT /{font} 10 Tf 13 TL {x} {y} Td {lines} ET\n"


def image_at(x: int, y: int, width: int, height: int) -> str:
    return f"q {width} 0 0 {height} {x} {y} cm /Logo Do Q\n"


def _stream(data: bytes, attributes: str = "") -> bytes:
    payload = zlib.compress(data)
    return (f"<< {attributes} /Length {len(payload)} /Filter /FlateDecode >>\nstream\n".encode()
            + payload + b"\nendstream")


def make_pdf(pages: Iterable[str], *, title: str = "", rotation: int = 0) -> bytes:
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # Page tree filled after allocating the content streams.
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        _stream(b"\x34\x6a\xb4" * (400 * 220), "/Type /XObject /Subtype /Image /Width 400 /Height 220 "
                "/ColorSpace /DeviceRGB /BitsPerComponent 8"),
        f"<< /Title <FEFF{title.encode('utf-16-be').hex()}> >>".encode(),
    ]
    children = []
    chinese_font = ""
    for commands in pages:
        if "/CN " in commands and not chinese_font:
            # Standard Simplified Chinese PDF font and predefined Unicode CMap.
            chinese_font = f" /CN {len(objects) + 1} 0 R"
            objects.append(b"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UCS2-H "
                           b"/DescendantFonts [<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light "
                           b"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> >>] >>")
        number = len(objects) + 1
        children.append(f"{number} 0 R")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Rotate {rotation} "
                       f"/Resources << /Font << /F 3 0 R{chinese_font} >> /XObject << /Logo 4 0 R >> >> "
                       f"/Contents {number + 1} 0 R >>".encode())
        objects.append(_stream(commands.encode("ascii")))
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(children)}] /Count {len(children)} >>".encode()
    output = bytearray(b"%PDF-1.7\n%\xd0\xd1\xd2\xd3\n")
    refs = ["0000000000 65535 f \n"]
    for number, body in enumerate(objects, 1):
        refs.append(f"{len(output):010} 00000 n \n")
        output.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    offset = len(output)
    output.extend(f"xref\n0 {len(refs)}\n{''.join(refs)}".encode())
    output.extend(f"trailer\n<< /Size {len(refs)} /Root 1 0 R /Info 5 0 R >>\nstartxref\n{offset}\n%%EOF\n".encode())
    return bytes(output)


def mixed_pdf(pages=72, visual_pages=(2, 60), *, scanned=False):
    content = []
    for number in range(1, pages + 1):
        page = "q .5 g 40 746 510 1 re f Q\n"
        if not scanned:
            page += text_at(f'Page {number}: product constraint {4100 + number}.', 40, 792)
            page += text_at('Requirements, dependencies and unresolved assumptions are preserved.', 40, 762)
        for row in range(4):
            page += f"q .95 g 40 {710 - row * 22} 510 22 re f Q\n"
            if not scanned:
                page += text_at(f'Table row {row}: limit {number * 100 + row}.', 45, 717 - row * 22)
        if number in visual_pages:
            page += image_at(40, 267, 500, 275)
        content.append(page)
    return make_pdf(content)
