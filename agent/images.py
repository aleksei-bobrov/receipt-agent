"""Getting a photo ready for the model: right way up, not too big, and JPEG.

Phones often store a photo sideways with a tag (EXIF) that says how to turn
it, and not every model reads that tag, so the pixels are turned here.
Big photos are shrunk: about 2000 pixels on the long side is enough to read
a receipt, and a smaller image costs less and gets a faster reply.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageOps

PHOTO_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}  # file names the scripts treat as photos
MAX_SIDE = 2000  # pixels on the long side
MAX_FILE_BYTES = 20 * 1024 * 1024  # refuse files over 20 MB
JPEG_QUALITY = 85


class NotAnImageError(Exception):
    """The file isn't an image that can be read, or it's too big."""


@dataclass(frozen=True)
class PreparedImage:
    jpeg: bytes
    width: int
    height: int
    original_width: int
    original_height: int


def prepare_image(data: bytes, max_side: int = MAX_SIDE) -> PreparedImage:
    """Turn the bytes of an image file into a JPEG for the model.

    Raises NotAnImageError for files that aren't images or are too big.
    """
    if len(data) > MAX_FILE_BYTES:
        raise NotAnImageError(f"the file is over {MAX_FILE_BYTES // (1024 * 1024)} MB")
    try:
        with Image.open(io.BytesIO(data)) as opened:
            original_width, original_height = opened.size
            image = ImageOps.exif_transpose(opened)  # turn it the way the camera meant
            image = image.convert("RGB")  # JPEG has no transparency or palettes
            image.thumbnail((max_side, max_side))  # shrink, keep the shape, never enlarge
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=JPEG_QUALITY)
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise NotAnImageError("this file isn't an image that can be read") from error

    return PreparedImage(
        jpeg=buffer.getvalue(),
        width=image.width,
        height=image.height,
        original_width=original_width,
        original_height=original_height,
    )
