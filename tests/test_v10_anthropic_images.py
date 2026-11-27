"""Lossless large-image transport, with no provider calls."""

import base64
import copy
import io
import random
import re

import pytest
from PIL import Image, ImageDraw

from cadai.v10.anthropic_images import image_blocks


def encoded(image, format="PNG"):
    data = io.BytesIO()
    image.save(data, format=format)
    return {"type": "image", "source": {
        "type": "base64", "media_type": "image/jpeg" if format == "JPEG" else "image/png",
        "data": base64.b64encode(data.getvalue()).decode("ascii")}}


def decoded(block):
    image = Image.open(io.BytesIO(base64.b64decode(block["source"]["data"])))
    image.load()
    return image


def patterned(mode, size):
    image = Image.new(mode, size)
    # Distinct boundaries, colours and fine marks make shifted or resized tiles
    # fail pixel reconstruction, including partial tiles at the source edges.
    draw = ImageDraw.Draw(image)
    for x in range(0, size[0], 13):
        fill = (x % 256) if mode == "L" else ((x % 256, 77, 193, x % 241) if mode == "RGBA" else (x % 256, 77, 193))
        draw.line((x, 0, size[0] - x - 1, size[1] - 1), fill=fill, width=1)
    return image


@pytest.mark.parametrize("mode,format", [("RGB", "PNG"), ("RGBA", "PNG"),
                                        ("L", "PNG"), ("RGB", "JPEG")])
def test_large_image_tiles_reconstruct_every_source_pixel(mode, format):
    block = encoded(patterned(mode, (4001, 2003)), format)
    original = decoded(block)
    before = copy.deepcopy(block)
    blocks = image_blocks(block)
    assert block == before
    assert len(blocks) == 14  # labelled overview plus six labelled tiles
    assert "supplemental and resized" in blocks[0]["text"]
    assert "every original decoded pixel" in blocks[0]["text"]
    assert "exclusive right/bottom" in blocks[0]["text"]
    assert max(decoded(blocks[1]).size) <= 960
    reconstructed = Image.new(original.mode, original.size)
    boxes = []
    for i in range(2, len(blocks), 2):
        label, tile_block = blocks[i:i + 2]
        assert "no resampling" in label["text"]
        match = re.search(r"source box \[(\d+), (\d+), (\d+), (\d+)\)", label["text"])
        box = tuple(map(int, match.groups()))
        tile = decoded(tile_block)
        assert tile.size == (box[2] - box[0], box[3] - box[1])
        assert max(tile.size) <= 2000
        reconstructed.paste(tile, box[:2])
        boxes.append(box)
    assert boxes == [(0, 0, 2000, 2000), (2000, 0, 4000, 2000), (4000, 0, 4001, 2000),
                     (0, 2000, 2000, 2003), (2000, 2000, 4000, 2003), (4000, 2000, 4001, 2003)]
    assert reconstructed.tobytes() == original.tobytes()


@pytest.mark.parametrize("size", [(2000, 2000), (1, 2000), (1999, 1379)])
def test_small_images_are_returned_verbatim(size):
    block = encoded(Image.new("RGB", size, "white"))
    block["cache_control"] = {"type": "ephemeral", "ttl": "1h"}
    before = copy.deepcopy(block)
    blocks = image_blocks(block)
    assert blocks == [before]
    assert blocks[0] is block


@pytest.mark.parametrize("size", [(2001, 1), (1, 2001), (2001, 2000)])
def test_edge_boundary_creates_tiles_without_dropping_a_row_or_column(size):
    blocks = image_blocks(encoded(Image.new("L", size, 128)))
    assert len(blocks) == 6
    tiles = [decoded(block) for block in blocks[3::2]]
    assert sum(tile.width * tile.height for tile in tiles) == size[0] * size[1]
    assert all(min(tile.size) >= 1 and max(tile.size) <= 2000 for tile in tiles)


def test_repeated_conversion_is_deterministic_for_cached_history():
    block = encoded(patterned("RGBA", (2001, 401)))
    assert image_blocks(block) == image_blocks(copy.deepcopy(block))


def test_noisy_rgba_splits_for_encoded_byte_limit_without_losing_pixels(monkeypatch):
    from cadai.v10 import anthropic_images
    monkeypatch.setattr(anthropic_images, "MAX_ENCODED_BYTES", 1200)
    original = Image.frombytes("RGBA", (81, 63), random.Random(7).randbytes(81 * 63 * 4))
    block = encoded(original)
    assert len(block["source"]["data"]) > 1200
    blocks = image_blocks(block)
    assert len(blocks) > 4
    reconstructed = Image.new("RGBA", original.size)
    area = 0
    for i in range(2, len(blocks), 2):
        match = re.search(r"source box \[(\d+), (\d+), (\d+), (\d+)\)", blocks[i]["text"])
        box = tuple(map(int, match.groups()))
        tile = decoded(blocks[i + 1])
        reconstructed.paste(tile, box[:2])
        area += tile.width * tile.height
    assert area == original.width * original.height
    assert reconstructed.tobytes() == original.tobytes()
    assert all(len(b["source"]["data"]) <= 1200 for b in blocks if b["type"] == "image")
    assert image_blocks(block) == blocks


@pytest.mark.parametrize("block", [None, {}, {"type": "image", "source": {}},
    {"type": "image", "source": {"type": "url", "url": "https://example.test/image.png"}},
    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "invalid!"}},
    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}])
def test_malformed_images_fail_loudly(block):
    with pytest.raises(ValueError, match="Invalid Anthropic image payload"):
        image_blocks(block)


def test_mismatched_image_media_type_is_rejected():
    block = encoded(Image.new("RGB", (32, 32)))
    block["source"]["media_type"] = "image/jpeg"
    with pytest.raises(ValueError, match="Invalid Anthropic image payload"):
        image_blocks(block)


def test_truncated_image_is_rejected_before_delivery():
    block = encoded(patterned("RGB", (512, 512)))
    raw = base64.b64decode(block["source"]["data"])
    block["source"]["data"] = base64.b64encode(raw[:len(raw) // 2]).decode("ascii")
    with pytest.raises(ValueError, match="Invalid Anthropic image payload"):
        image_blocks(block)
