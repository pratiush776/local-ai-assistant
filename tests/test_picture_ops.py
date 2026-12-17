"""Exact chat edits on an asymmetric image with private metadata and alpha."""

import io

import pytest
from PIL import Image, ImageOps
from PIL.PngImagePlugin import PngInfo

from assistant import picture_ops
from assistant.conversations import attachments, record


def sample(orientation=1):
    image = Image.new("RGBA", (8, 4), (215, 74, 55, 128))
    image.putpixel((0, 0), (43, 120, 230, 0))
    buffer = io.BytesIO()
    extra = PngInfo()
    extra.add_text("Description", "private")
    exif = Image.Exif()
    exif[274] = orientation
    image.save(buffer, format="PNG", pnginfo=extra, exif=exif)
    return buffer.getvalue()


def read(data):
    return Image.open(io.BytesIO(data))


@pytest.mark.parametrize(
    ("request_text", "size"),
    [
        ("Please rotate this photo 90 degrees clockwise.", (4, 8)),
        ("rotate it counterclockwise", (4, 8)),
        ("flip horizontally", (8, 4)),
        ("Can you crop this to a square?", (4, 4)),
        ("crop the picture to 4:3", (5, 4)),
        ("Resize to 20 × 10 pixels", (20, 10)),
        ("Make it black and white", (8, 4)),
        ("a little darker", (8, 4)),
        ("sharpen the image", (8, 4)),
    ],
)
def test_copy_is_lossless_upright_and_stripped(request_text, size):
    assert picture_ops.precise(request_text)
    original = sample()
    edited = read(picture_ops.apply(original, request_text))
    assert edited.size == size and edited.format == "PNG" and edited.mode == "RGBA"
    assert "Description" not in edited.info and "exif" not in edited.info
    assert read(original).info["Description"] == "private"


def test_mask_follows_display_orientation_and_keeps_original_pixels():
    source = sample(6)
    original = ImageOps.exif_transpose(read(source))
    bounds = (0, 0, 0.5, 1)
    after = read(picture_ops.apply(source, "make it brighter", bounds))
    assert after.size == original.size == (4, 8)
    assert after.getpixel((0, 2)) != original.getpixel((0, 2))
    assert after.crop((2, 0, 4, 8)).tobytes() == original.crop((2, 0, 4, 8)).tobytes()
    assert after.getchannel("A").tobytes() == original.getchannel("A").tobytes()
    assert picture_ops.precise("crop", bounds)
    crop = read(picture_ops.apply(source, "crop to selection", bounds))
    assert crop.tobytes() == original.crop((0, 0, 2, 8)).tobytes()


def test_unbounded_resize_and_invalid_regions_are_rejected():
    with pytest.raises(ValueError):
        picture_ops.apply(sample(), "resize to 8192x8192")
    for box in [(1, 0, 0, 1), (0, 0, 1, float("nan")), (0, False, 1, 1), (-1, 0, 1, 1)]:
        assert not attachments.valid_region(box)
        with pytest.raises(ValueError):
            picture_ops.apply(sample(), "warm up", box)
        with pytest.raises(record.RecordError):
            record.validate_payload(
                "user", {"text": "blur", "surface": "web", "region": list(box)}
            )


def test_only_complete_precise_instructions_match():
    for text in [
        "crop",
        "rotate 90 and remove people",
        "make my jacket darker",
        "resize my meeting",
        "how do I flip it?",
    ]:
        assert not picture_ops.precise(text)
