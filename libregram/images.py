"""Bounded thumbnail decoding and private disk cache.

Only resized RGB pixels are persisted. All image work runs off the event loop
on one worker, so parallel views cannot multiply peak decoder memory usage.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from io import BytesIO
from pathlib import Path
from struct import error as StructError
from tempfile import NamedTemporaryFile
from uuid import NAMESPACE_URL, uuid5

from PIL import Image, ImageOps

from .db import private_directory

MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_EDGE = 2048
_MAX_ENTRIES = 2048
_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="thumbnail")


def _check_size(width: int, height: int) -> None:
    if (
        min(width, height) < 1
        or max(width, height) > 16384
        or width * height > MAX_PIXELS
    ):
        raise ValueError("Слишком большой размер изображения")


def _check_webp(data: bytes) -> None:
    # libwebp may allocate its canvas during Image.open, before Pillow returns
    # dimensions. The first WebP chunk specifies one of three header layouts.
    tag = data[12:16]
    if tag == b"VP8X":
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
    elif tag == b"VP8L":
        height_bits, width_bits = divmod(int.from_bytes(data[21:25], "little"), 16384)
        width, height = width_bits + 1, height_bits % 16384 + 1
    elif tag == b"VP8 ":
        width = int.from_bytes(data[26:28], "little") % 16384
        height = int.from_bytes(data[28:30], "little") % 16384
    else:
        raise ValueError("Неизвестный формат WebP")
    _check_size(width, height)


def _check_quality(quality: int) -> None:
    if type(quality) is not int or not 1 <= quality <= MAX_EDGE:
        raise ValueError("Недопустимый размер миниатюры")


def _decode(data: bytes, quality: int) -> Image.Image:
    _check_quality(quality)
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES:
        raise ValueError("Недопустимый размер файла")
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        _check_webp(data)
    try:
        formats = ("JPEG", "PNG", "WEBP", "GIF", "BMP")
        with Image.open(BytesIO(data), formats=formats) as source:
            _check_size(*source.size)
            # Only the first frame. JPEG draft reduction can run during decode.
            source.thumbnail((quality, quality), Image.Resampling.LANCZOS)
            ImageOps.exif_transpose(source, in_place=True)
            if source.has_transparency_data:
                with source.convert("RGBA") as rgba:
                    result = Image.new("RGB", source.size, "#191724")
                    result.paste(rgba, mask=rgba.getchannel("A"))
            else:
                result = source.convert("RGB")
                result.info.clear()
            return result
    except (
        Image.DecompressionBombError,
        OSError,
        SyntaxError,
        TypeError,
        ValueError,
        OverflowError,
        LookupError,
        StructError,
    ) as error:
        raise ValueError("Не удалось прочитать изображение") from error


async def decode(data: bytes, quality: int) -> Image.Image:
    """Decode a thumbnail to caller-owned RGB pixels, preserving aspect ratio."""
    return await asyncio.get_running_loop().run_in_executor(
        _WORKER, _decode, data, quality
    )


class ImageCache:
    def __init__(self, root: Path, account: str, limit_mb: int = 64) -> None:
        if type(limit_mb) is not int or limit_mb < 0 or not account:
            raise ValueError("Проверьте настройки кэша")
        self.directory = root / uuid5(NAMESPACE_URL, "libregram/images/" + account).hex
        self._limit = limit_mb * 1024 * 1024
        self._gate = asyncio.Lock()
        self._generation = 0

    def _read(self, path: Path, quality: int) -> Image.Image | None:
        private_directory(self.directory)
        if path.is_symlink() or not path.is_file():
            return None
        try:
            if path.stat().st_size <= min(self._limit, MAX_BYTES):
                result = _decode(path.read_bytes(), quality)
                path.touch()
                return result
        except (OSError, ValueError):
            pass
        path.unlink(missing_ok=True)
        return None

    def _store(self, path: Path, image: Image.Image) -> None:
        private_directory(self.directory)
        tmp = None
        try:
            with NamedTemporaryFile(
                dir=self.directory, suffix=".tmp", delete=False
            ) as stream:
                tmp = Path(stream.name)
                image.save(stream, format="PNG", compress_level=2)
                size = stream.tell()
            if size > min(self._limit, MAX_BYTES):
                return
            entries = []
            for other in self.directory.glob("*.png"):
                if other != path and not other.is_symlink() and other.is_file():
                    meta = other.stat()
                    entries.append((meta.st_mtime_ns, other, meta.st_size))
            total = size + sum(item[2] for item in entries)
            entries.sort(reverse=True)
            while total > self._limit or len(entries) >= _MAX_ENTRIES:
                _, oldest, count = entries.pop()
                oldest.unlink(missing_ok=True)
                total -= count
            os.replace(tmp, path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    async def get(
        self, peer: int, mid: int, quality: int, fetch: Callable[[], Awaitable[bytes]]
    ) -> Image.Image:
        """Fetch on a miss. Concurrent requests share disk hits, never PIL objects."""
        _check_quality(quality)
        key = uuid5(NAMESPACE_URL, f"v1/{peer}/{mid}/{quality}").hex
        path = self.directory / (key + ".png")
        generation = self._generation
        loop = asyncio.get_running_loop()
        async with self._gate:
            if self._limit:
                # A read-only or full cache must not prevent displaying a photo.
                with suppress(OSError):
                    cached = await loop.run_in_executor(
                        _WORKER, self._read, path, quality
                    )
                    if cached is not None:
                        return cached
            result = await decode(await fetch(), quality)
            if self._limit and generation == self._generation:
                with suppress(OSError):
                    await loop.run_in_executor(_WORKER, self._store, path, result)
            return result

    def _clear(self) -> None:
        if not self.directory.exists():
            return
        private_directory(self.directory)
        for entry in self.directory.iterdir():
            if entry.suffix in {".png", ".tmp"} and (
                entry.is_symlink() or entry.is_file()
            ):
                entry.unlink(missing_ok=True)

    async def clear(self) -> None:
        """Clear this account without waiting for network operations to finish."""
        self._generation += 1
        await asyncio.get_running_loop().run_in_executor(_WORKER, self._clear)
