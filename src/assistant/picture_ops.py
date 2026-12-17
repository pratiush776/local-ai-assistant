"""Exact operations for the picture worker. Only a complete instruction may match.

The same parser runs at approval and render time. A partial match must never
silently drop another request ("rotate it and replace the background").
"""

import io
import math
import re
from dataclasses import dataclass

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from assistant.conversations.attachments import Region, valid_region


@dataclass(frozen=True)
class _Edit:
    action: str
    x: int = 0
    y: int = 0


_POLITE = re.compile(
    r"^(?:(?:hey )?splash[, ]+)?(?:(?:can|could|would|will) you )?"
    r"(?:(?:please|now|then|just|also|actually)[:, ]+){0,3}(?:edit:\s*)?"
)
_SUBJECT = re.compile(
    r"\b(?:(?:the|this|that|my|your) )?(?:photo(?:graph)?|image|picture|"
    r"selected (?:area|region)|selection|it|this|that)\b"
)
_FILTERS = {
    "grayscale": (
        "black and white",
        "black & white",
        "grayscale",
        "greyscale",
        "desaturate",
        "monochrome",
    ),
    "brighten": ("brighten", "brighten up", "lighten", "brighter", "lighter"),
    "darken": ("darken", "darker", "dimmer"),
    "warm": ("warmer", "warm", "warm up"),
    "cool": ("cooler", "cool", "cool down"),
    "sharpen": ("sharpen", "sharper"),
    "blur": ("blur", "blurry"),
    "contrast": ("increase contrast", "more contrast", "higher contrast"),
    "saturate": ("increase saturation", "more saturated", "more vibrant"),
}


def _parse(instruction: str) -> _Edit | None:
    words = " ".join(instruction.lower().split()).strip(" .?!")
    words = _POLITE.sub("", words).removesuffix(" please").rstrip(",")
    selected = words in (
        "crop",
        "crop to selection",
        "crop to the selection",
        "crop to selected area",
    )
    if selected:
        return _Edit("selection")
    words = " ".join(_SUBJECT.sub("", words, count=1).split())
    if match := re.fullmatch(
        r"(?:rotate|turn) (90|180|270)(?:°| degrees?)?(?: (clockwise|counter[ -]?clockwise|anticlockwise|left|right))?",
        words,
    ):
        angle = int(match[1])
        return _Edit(
            "rotate", angle if match[2] in (None, "clockwise", "right") else -angle
        )
    if words in (
        "rotate left",
        "rotate right",
        "rotate clockwise",
        "rotate counterclockwise",
    ):
        return _Edit(
            "rotate", -90 if words.endswith(("left", "counterclockwise")) else 90
        )
    if words in (
        "mirror",
        "flip horizontally",
        "flip horizontal",
        "mirror horizontally",
    ):
        return _Edit("mirror")
    if words in ("flip vertically", "flip vertical", "flip upside down"):
        return _Edit("flip")
    if match := re.fullmatch(
        r"resize (?:to )?(\d{1,5})\s*(?:x|×|by)\s*(\d{1,5})(?: ?px| pixels)?", words
    ):
        return _Edit("resize", int(match[1]), int(match[2]))
    if words in (
        "crop square",
        "crop to square",
        "crop to a square",
        "make square",
        "square crop",
    ):
        return _Edit("crop", 1, 1)
    if match := re.fullmatch(
        r"(?:center )?crop (?:to )?(\d{1,3}):(\d{1,3})(?: aspect ratio)?", words
    ):
        return _Edit("crop", int(match[1]), int(match[2]))
    words = re.sub(r"^(?:make |turn (?:into )?|convert to |apply )", "", words)
    subtle = re.match(r"(?:a little |a bit |slightly )", words)
    if subtle:
        words = words[subtle.end() :]
    for action, phrases in _FILTERS.items():
        if words in phrases:
            return _Edit(action, 8 if subtle else 18)
    return None


def precise(instruction: str, region: Region | None = None) -> bool:
    """Whether an instruction is self-contained and needs no diffusion model."""
    edit = _parse(instruction)
    return edit is not None and (edit.action != "selection" or region is not None)


def check_size(width: int, height: int) -> None:
    if (
        min(width, height) < 1
        or max(width, height) > 8192
        or width * height > 24_000_000
    ):
        raise ValueError(
            "This picture needs dimensions within 8192 pixels and 24 megapixels."
        )


def _transform(image: Image.Image, edit: _Edit) -> Image.Image:
    match edit.action:
        case "rotate":
            return image.rotate(-edit.x, expand=True)
        case "mirror":
            return ImageOps.mirror(image)
        case "flip":
            return ImageOps.flip(image)
        case "resize":
            check_size(edit.x, edit.y)
            return image.resize((edit.x, edit.y), Image.Resampling.LANCZOS)
        case "crop":
            check_size(edit.x, edit.y)
            ratio = edit.x / edit.y
            w = max(1, min(image.width, round(image.height * ratio)))
            h = max(1, min(image.height, round(image.width / ratio)))
            x, y = (image.width - w) // 2, (image.height - h) // 2
            return image.crop((x, y, x + w, y + h))
    rgb = image.convert("RGB")
    amount = edit.x / 100
    match edit.action:
        case "grayscale":
            rgb = ImageOps.grayscale(rgb).convert("RGB")
        case "brighten" | "darken":
            rgb = ImageEnhance.Brightness(rgb).enhance(
                1 + (amount if edit.action == "brighten" else -amount)
            )
        case "warm" | "cool":
            shift = amount if edit.action == "warm" else -amount
            red, green, blue = rgb.split()
            rgb = Image.merge(
                "RGB",
                (
                    red.point(lambda x: x * (1 + shift / 2)),
                    green,
                    blue.point(lambda x: x * (1 - shift / 2)),
                ),
            )
        case "sharpen":
            rgb = ImageEnhance.Sharpness(rgb).enhance(1 + 4 * amount)
        case "blur":
            rgb = rgb.filter(
                ImageFilter.GaussianBlur(max(1, min(rgb.size) * amount / 12))
            )
        case "contrast":
            rgb = ImageEnhance.Contrast(rgb).enhance(1 + amount)
        case "saturate":
            rgb = ImageEnhance.Color(rgb).enhance(1 + amount)
        case _:
            raise ValueError("This edit needs a selection.")
    if image.mode == "RGBA":
        rgb.putalpha(image.getchannel("A"))
    return rgb


def apply(data: bytes, instruction: str, region: Region | None = None) -> bytes:
    """A new upright lossless copy with no EXIF, GPS, prompt or private metadata."""
    edit = _parse(instruction)
    if edit is None:
        raise ValueError("Unsupported adjustment.")
    with Image.open(io.BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as source:
        check_size(*source.size)
        if getattr(source, "is_animated", False):
            raise ValueError("Choose a still picture first.")
        mode = "RGBA" if source.has_transparency_data else "RGB"
        profile = (
            source.info.get("icc_profile") if source.mode in ("RGB", "RGBA") else None
        )
        image = ImageOps.exif_transpose(source).convert(mode)
    if region is not None:
        if not valid_region(region):
            raise ValueError("Invalid selection.")
        w, h = image.size
        box = (
            int(region[0] * w),
            int(region[1] * h),
            math.ceil(region[2] * w),
            math.ceil(region[3] * h),
        )
        part = image.crop(box)
        if edit.action == "selection":
            image = part
        else:
            changed = _transform(part, edit)
            if changed.size != part.size:
                raise ValueError(
                    "Clear the selection before changing the picture dimensions."
                )
            image.paste(changed, box)
    else:
        image = _transform(image, edit)
    image.info.clear()
    result = io.BytesIO()
    image.save(result, format="PNG", icc_profile=profile)
    return result.getvalue()
