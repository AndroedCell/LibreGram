"""Thumbnail handling exercises Pillow locally, without Telegram or the network."""

import asyncio
import os
from io import BytesIO
from pathlib import Path
from random import Random
from stat import S_IMODE
from unittest.mock import AsyncMock
from zlib import crc32

import pytest
from PIL import Image

from libregram.images import MAX_BYTES, ImageCache, decode


def picture(fmt: str = "PNG", **kwargs) -> bytes:
    buffer = BytesIO()
    with Image.new("RGB", (120, 80), "#ffeecc") as source:
        source.save(buffer, format=fmt, **kwargs)
    return buffer.getvalue()


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "GIF", "WEBP", "BMP"])
async def test_resize(fmt: str) -> None:
    small = await decode(picture(fmt), 60)
    assert small.size == (60, 40)
    assert small.mode == "RGB"
    assert not small.info


async def test_orientation_and_metadata(tmp_path: Path) -> None:
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "PRIVATE_CAPTION"
    fetch = AsyncMock(return_value=picture("JPEG", exif=exif))
    cache = ImageCache(tmp_path, "account")
    for _ in range(2):
        image = await cache.get(4, 5, 60, fetch)
        assert image.size == (40, 60)
        assert not image.info
    fetch.assert_awaited_once()
    (path,) = cache.directory.glob("*.png")
    assert b"PRIVATE_CAPTION" not in path.read_bytes()


async def test_alpha() -> None:
    stream = BytesIO()
    Image.new("RGBA", (2, 2), "#ff000000").save(stream, "WEBP", lossless=True)
    result = await decode(stream.getvalue(), 60)
    assert result.size == (2, 2)
    assert result.getpixel((0, 0)) == (25, 23, 36)


async def test_reject_huge_image_before_pixel_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = bytearray(picture())
    source[16:24] = (4001).to_bytes(4, "big") * 2
    source[29:33] = crc32(source[12:29]).to_bytes(4, "big")
    monkeypatch.setattr(
        Image.Image, "thumbnail", lambda *_: pytest.fail("unsafe allocation")
    )
    with pytest.raises(ValueError):
        await decode(bytes(source), 100)


async def test_invalid_input() -> None:
    for data in [
        b"",
        b"<svg></svg>",
        bytes(MAX_BYTES + 1),
        b"RIFF....WEBPVP8X" + b"\xff" * 14,
    ]:
        with pytest.raises(ValueError):
            await decode(data, 64)
    for quality in [0, -1, 999999]:
        with pytest.raises(ValueError):
            await decode(picture(), quality)


async def test_private_account_cache_and_clear(tmp_path: Path) -> None:
    fetch = AsyncMock(return_value=picture())
    first, second = ImageCache(tmp_path, "../other"), ImageCache(tmp_path, "other")
    assert first.directory.parent == tmp_path
    assert first.directory != second.directory
    a, b = await asyncio.gather(*(first.get(-99, 4, 60, fetch) for _ in range(2)))
    assert a is not b
    fetch.assert_awaited_once()
    await first.get(-99, 4, 30, fetch)
    await first.get(-98, 4, 30, fetch)
    await second.get(-99, 4, 60, fetch)
    assert fetch.await_count == 4
    assert len(list(first.directory.iterdir())) == 3
    if os.name == "posix":
        assert S_IMODE(first.directory.stat().st_mode) == 0o700
        for file in first.directory.iterdir():
            assert S_IMODE(file.stat().st_mode) == 0o600
    await first.clear()
    assert not list(first.directory.iterdir())
    assert list(second.directory.iterdir())


async def test_eviction_corruption_and_disabled(tmp_path: Path) -> None:
    data = BytesIO()
    pixels = Random(19).randbytes(450 * 450 * 3)
    Image.frombytes("RGB", (450, 450), pixels).save(data, format="PNG")
    fetch = AsyncMock(return_value=data.getvalue())
    cache = ImageCache(tmp_path, "a", limit_mb=1)
    await cache.get(1, 1, 450, fetch)
    (oldest,) = cache.directory.iterdir()
    await cache.get(1, 2, 450, fetch)
    assert not oldest.exists()
    (current,) = cache.directory.iterdir()
    assert current.stat().st_size <= 1024 * 1024
    current.write_bytes(b"not a picture")
    await cache.get(1, 2, 450, fetch)
    assert fetch.await_count == 3
    disabled = ImageCache(tmp_path, "b", limit_mb=0)
    await disabled.get(1, 2, 450, fetch)
    assert not disabled.directory.exists()


async def test_clear_in_flight(tmp_path: Path) -> None:
    cache = ImageCache(tmp_path, "test")
    busy, finish = asyncio.Event(), asyncio.Event()

    async def fetch() -> bytes:
        busy.set()
        await finish.wait()
        return picture()

    pending = asyncio.create_task(cache.get(1, 2, 120, fetch))
    await asyncio.wait_for(busy.wait(), 2)
    await asyncio.wait_for(cache.clear(), 2)
    finish.set()
    await pending
    assert not list(cache.directory.iterdir())


async def test_unwritable_cache(tmp_path: Path) -> None:
    unavailable = tmp_path / "file"
    unavailable.write_text("intact")
    cache = ImageCache(unavailable, "a")
    result = await cache.get(1, 2, 120, AsyncMock(return_value=picture()))
    assert result.size == (120, 80)
    assert unavailable.read_text() == "intact"
