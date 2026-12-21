"""Validate, decode and orient uploaded images. Everything stays in memory."""

import io

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

register_heif_opener()

ALLOWED_CONTENT_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/heic",
    "image/heif",
}
# Pillow format names that correspond to the allowed types.
_ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "HEIF"}
MAX_BYTES = 10 * 1024 * 1024
MAX_SIDE = 1600
MAX_PIXELS = 100_000_000  # decompression-bomb guard


class ImageError(Exception):
    def __init__(self, code: str, message: str | None = None):
        super().__init__(message or code)
        self.code = code


def _normalise(content_type: str) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def load_image(
    data: bytes,
    content_type: str,
    max_bytes: int | None = MAX_BYTES,
    max_side: int | None = MAX_SIDE,
) -> Image.Image:
    """Return an RGB, EXIF-oriented image, downscaled so its longest side <= max_side.

    The declared content type must be allowed, but the actual bytes decide the
    format (phones/browsers often mislabel HEIC); bytes that are not an allowed
    format are rejected as bad_type. None disables the size/downscale limits.
    """
    if _normalise(content_type) not in ALLOWED_CONTENT_TYPES:
        raise ImageError("bad_type")
    if max_bytes is not None and len(data) > max_bytes:
        raise ImageError("too_large")
    try:
        img = Image.open(io.BytesIO(data))
        if img.format not in _ALLOWED_FORMATS:
            raise ImageError("bad_type")
        if img.width * img.height > MAX_PIXELS:
            raise ImageError("corrupt", "image dimensions too large")
        img.load()
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGB")
    except ImageError:
        raise
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
    ) as e:
        raise ImageError("corrupt") from e
    if max_side is not None and max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return img
