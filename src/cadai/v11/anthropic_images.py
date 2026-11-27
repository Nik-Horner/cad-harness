"""Preserve image detail within Anthropic's many-image dimension limit."""

import base64
import binascii
import io

from PIL import Image


MAX_EDGE = 2000
OVERVIEW_EDGE = 960
MAX_ENCODED_BYTES = 10_000_000
FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG",
           "image/gif": "GIF", "image/webp": "WEBP"}


def _png(image):
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return {"type": "image", "source": {
        "type": "base64", "media_type": "image/png",
        "data": base64.b64encode(buffer.getvalue()).decode("ascii")}}


def image_blocks(block):
    """Keep small images verbatim; tile oversized images without dropping pixels.

    Coordinate boxes use the decoded source pixel grid, before any EXIF display
    rotation. JPEG tiles preserve decoded pixels, without another lossy encode.
    The overview is supplemental; only it is resized. No image is removed from
    history, so request byte/count and context limits still apply.
    """
    try:
        source = block["source"]
        if (block.get("type") != "image" or source.get("type") != "base64"
                or source.get("media_type") not in FORMATS):
            raise ValueError("unsupported image source or media type")
        payload = base64.b64decode(source["data"], validate=True)
        with Image.open(io.BytesIO(payload)) as check:
            if check.format != FORMATS[source["media_type"]]:
                raise ValueError("image data does not match its media type")
            check.verify()
        with Image.open(io.BytesIO(payload)) as opened:
            opened.load()
            if max(opened.size) <= MAX_EDGE and len(source["data"]) <= MAX_ENCODED_BYTES:
                return [block]
            # PNG does not encode JPEG's CMYK mode. Preserve displayed colour
            # and palette transparency while keeping every spatial sample.
            if opened.mode in ("CMYK", "YCbCr"):
                image = opened.convert("RGB")
            elif opened.mode == "P":
                image = opened.convert("RGBA")
            else:
                image = opened.copy()
    except (KeyError, TypeError, AttributeError, ValueError, OSError, binascii.Error) as exc:
        raise ValueError("Invalid Anthropic image payload; no image was discarded") from exc

    width, height = image.size
    tiles = []

    def append_tile(box):
        tile = _png(image.crop(box))
        if len(tile["source"]["data"]) <= MAX_ENCODED_BYTES:
            tiles.append((box, tile))
            return
        left, top, right, bottom = box
        if right - left >= bottom - top and right - left > 1:
            middle = (left + right) // 2
            append_tile((left, top, middle, bottom))
            append_tile((middle, top, right, bottom))
        elif bottom - top > 1:
            middle = (top + bottom) // 2
            append_tile((left, top, right, middle))
            append_tile((left, middle, right, bottom))
        else:
            raise ValueError("Anthropic image byte limit cannot hold a single pixel")

    for top in range(0, height, MAX_EDGE):
        for left in range(0, width, MAX_EDGE):
            append_tile((left, top, min(left + MAX_EDGE, width), min(top + MAX_EDGE, height)))
    overview = image.copy()
    overview.thumbnail((OVERVIEW_EDGE, OVERVIEW_EDGE), Image.Resampling.LANCZOS)
    preview = _png(overview)
    while len(preview["source"]["data"]) > MAX_ENCODED_BYTES:
        if max(overview.size) == 1:
            raise ValueError("Anthropic image byte limit cannot hold a one-pixel overview")
        overview.thumbnail((max(1, overview.width // 2), max(1, overview.height // 2)),
                           Image.Resampling.LANCZOS)
        preview = _png(overview)
    result = [{"type": "text", "text": (
        f"Image transport: source {width} x {height} pixels. The following "
        f"{overview.width} x {overview.height} overview is supplemental and resized. "
        f"Then {len(tiles)} lossless PNG tiles retain every original decoded pixel; "
        "read fine details from those tiles. Tile boxes use original source pixels "
        "with origin at the top left, x rightward, y downward, and exclusive right/bottom edges.")},
        preview]
    for index, (box, tile) in enumerate(tiles, 1):
        left, top, right, bottom = box
        result.append({"type": "text", "text": (
            f"Original-pixel tile {index}/{len(tiles)}: "
            f"source box [{left}, {top}, {right}, {bottom}); "
            f"{right - left} x {bottom - top} pixels, no resampling.")})
        result.append(tile)
    return result
