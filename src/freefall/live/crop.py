"""Map a normalized crop answer into the stream, leaving desktop mapping to the client."""

from dataclasses import dataclass, replace
from io import BytesIO

from PIL import Image

from ..types import Frame


@dataclass(frozen=True)
class Crop:
    image: Image.Image
    rect: tuple[int, int, int, int]
    size: tuple[int, int]

    def project(self, x, y):
        left, top, w, h = self.rect
        return (left + x * w) / self.size[0], (top + y * h) / self.size[1]


def pixel(frame, point):
    return tuple(min(n - 1, max(0, round(v * n))) for v, n in zip(point, (frame.width, frame.height)))


async def close_up(frame: Frame, full, rect, capture_crop):
    if capture_crop and full.size == (frame.width, frame.height):
        part = await capture_crop(frame, rect)
        if part is not None:
            return part
    x, y, w, h = rect
    return Crop(full.crop((x, y, x + w, y + h)), rect, full.size)


def _cover(image, box):
    x0, y0, x1, y1 = (min(n, max(0, round(v))) for v, n in zip(box, image.size * 2))
    if x1 > x0 and y1 > y0:
        part = image.crop((x0, y0, x1, y1))
        image.paste(max(part.getcolors(part.width * part.height))[1], (x0, y0, x1, y1))  # in the colour most of it has


def covered(frame: Frame, box) -> Frame:
    """The same frame with one part (x0, y0, x1, y1 in its pixels) painted over."""
    with Image.open(BytesIO(frame.jpeg)) as im:
        full = im.convert("RGB")
    _cover(full, [v * n / m for v, n, m in zip(box, full.size * 2, (frame.width, frame.height) * 2)])
    out = BytesIO()
    full.save(out, "JPEG", quality=90)
    return replace(frame, jpeg=out.getvalue())


def covering(capture_crop, box):
    """`capture_crop` with that part painted over in its close-ups."""
    async def capture(frame, rect):
        part = await capture_crop(frame, rect)
        if part is not None:
            _cover(part.image, [v * n / m - o for v, n, m, o in zip(box, part.size * 2, (frame.width, frame.height) * 2, part.rect[:2] * 2)])
        return part

    return capture_crop and capture


def decode(jpeg, rect, size, frame, requested):
    if not isinstance(rect, list) or not isinstance(size, list) or len(rect) != 4 or len(size) != 2:
        return None
    if any(type(n) is not int or not 0 <= n <= 0xFFFFFFFF for n in rect + size):
        return None
    if not 0 < rect[2] * rect[3] <= 16_000_000:
        return None
    for i, sent in enumerate((frame.width, frame.height)):
        a, b = requested[i], requested[i] + requested[i + 2]
        if not 0 <= a < b <= sent or rect[i] != a * size[i] // sent:
            return None
        if rect[i] + rect[i + 2] != (b * size[i] + sent - 1) // sent:
            return None
    with Image.open(BytesIO(jpeg), formats=["JPEG"]) as image:
        if image.size == tuple(rect[2:]):
            return Crop(image.convert("RGB"), tuple(rect), tuple(size))
