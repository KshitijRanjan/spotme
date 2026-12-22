import io

import pytest
from PIL import Image
from pillow_heif import register_heif_opener

from spotme import images
from spotme.images import MAX_BYTES, ImageError, load_image

register_heif_opener()


def _encode(img: Image.Image, fmt: str, **kw) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **kw)
    return buf.getvalue()


def _exif_orientation(value: int) -> bytes:
    exif = Image.Exif()
    exif[0x0112] = value
    return exif.tobytes()


@pytest.fixture
def jpeg_bytes() -> bytes:
    return _encode(Image.new("RGB", (64, 32), (200, 10, 10)), "JPEG")


@pytest.fixture
def heic_rotated_bytes() -> bytes:
    """Landscape 64x32 stored with EXIF orientation 6 (display rotated 90 degrees)."""
    img = Image.new("RGB", (64, 32), (10, 200, 10))
    return _encode(img, "HEIF", exif=_exif_orientation(6))


def test_rejects_bad_type(jpeg_bytes):
    with pytest.raises(ImageError) as e:
        load_image(jpeg_bytes, "image/gif")
    assert e.value.code == "bad_type"


def test_rejects_over_10mb():
    with pytest.raises(ImageError) as e:
        load_image(b"\0" * (MAX_BYTES + 1), "image/jpeg")
    assert e.value.code == "too_large"


def test_max_bytes_none_allows_large_input():
    big = _encode(Image.new("RGB", (64, 64)), "PNG") + b"\0" * (MAX_BYTES + 1)
    # trailing garbage after a valid PNG is ignored by the decoder
    assert load_image(big, "image/png", max_bytes=None).size == (64, 64)
    with pytest.raises(ImageError) as e:
        load_image(big, "image/png")
    assert e.value.code == "too_large"


def test_rejects_corrupt_bytes():
    with pytest.raises(ImageError) as e:
        load_image(b"definitely not an image", "image/jpeg")
    assert e.value.code == "corrupt"


def test_rejects_truncated_image(jpeg_bytes):
    with pytest.raises(ImageError) as e:
        load_image(jpeg_bytes[: len(jpeg_bytes) // 2], "image/jpeg")
    assert e.value.code == "corrupt"


def test_heic_exif_rotation_applied(heic_rotated_bytes):
    img = load_image(heic_rotated_bytes, "image/heic")
    assert img.mode == "RGB"
    assert img.height > img.width


def test_png_with_alpha_converted_to_rgb():
    data = _encode(Image.new("RGBA", (20, 20), (255, 0, 0, 128)), "PNG")
    img = load_image(data, "image/png")
    assert img.mode == "RGB"


def test_webp_and_jpeg_decode(jpeg_bytes):
    webp = _encode(Image.new("RGB", (30, 30)), "WEBP")
    assert load_image(webp, "image/webp").size == (30, 30)
    assert load_image(jpeg_bytes, "image/jpeg").size == (64, 32)


def test_downscales_max_side_to_1600():
    data = _encode(Image.new("RGB", (3200, 1600)), "JPEG")
    assert load_image(data, "image/jpeg").size == (1600, 800)


def test_max_side_is_a_parameter():
    data = _encode(Image.new("RGB", (400, 200)), "JPEG")
    assert load_image(data, "image/jpeg", max_side=100).size == (100, 50)
    assert load_image(data, "image/jpeg", max_side=None).size == (400, 200)


def test_small_image_not_upscaled(jpeg_bytes):
    assert load_image(jpeg_bytes, "image/jpeg").size == (64, 32)


def test_content_type_normalised(jpeg_bytes):
    assert load_image(jpeg_bytes, "Image/JPEG; charset=binary").size == (64, 32)


def test_mislabelled_type_decodes_by_actual_bytes(heic_rotated_bytes):
    # phones/browsers often label HEIC as jpeg; the bytes decide
    assert load_image(heic_rotated_bytes, "image/jpeg").height > 32 - 1


def test_disallowed_actual_format_rejected_even_if_label_allowed():
    gif = _encode(Image.new("P", (10, 10)), "GIF")
    with pytest.raises(ImageError) as e:
        load_image(gif, "image/jpeg")
    assert e.value.code == "bad_type"


def test_decompression_bomb_is_corrupt(jpeg_bytes, monkeypatch):
    monkeypatch.setattr(images, "MAX_PIXELS", 100)
    with pytest.raises(ImageError) as e:
        load_image(jpeg_bytes, "image/jpeg")
    assert e.value.code == "corrupt"


def test_max_pixels_argument_overrides_default(jpeg_bytes):
    with pytest.raises(ImageError) as e:
        load_image(jpeg_bytes, "image/jpeg", max_pixels=100)
    assert e.value.code == "corrupt"
    assert load_image(jpeg_bytes, "image/jpeg", max_pixels=64 * 32).size == (64, 32)


def test_selfie_pixel_cap_is_below_bulk_cap():
    assert images.SELFIE_MAX_PIXELS == 50_000_000 < images.MAX_PIXELS


def test_multi_picture_camera_jpeg_is_accepted_as_its_first_frame():
    """Many cameras write JPEGs with an embedded preview; Pillow reports these as MPO."""
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), "red").save(
        buf, format="MPO", save_all=True, append_images=[Image.new("RGB", (100, 75), "blue")]
    )
    img = load_image(buf.getvalue(), "image/jpeg")
    assert img.size == (400, 300)
    r, g, b = img.getpixel((200, 150))
    assert r > 200 and g < 60 and b < 60
