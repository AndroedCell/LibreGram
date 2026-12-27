"""Only explicit UI actions call preview, play and open_file."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from rich.style import Style
from rich.text import Text

from .security import clean

_RESERVED = re.compile(
    r"(?:con|prn|aux|nul|clock\$|conin\$|conout\$|com\d|lpt\d)$", re.IGNORECASE
)
_VIEWABLE = frozenset(
    [
        ".txt",
        ".log",
        ".md",
        ".csv",
        ".pdf",
        ".odt",
        ".ods",
        ".odp",
        ".docx",
        ".xlsx",
        ".pptx",
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".bmp",
        ".gif",
        ".heic",
        ".avif",
        ".webm",
        ".mkv",
        ".mov",
        ".mp4",
        ".mp3",
        ".m4a",
        ".flac",
        ".ogg",
        ".oga",
        ".opus",
        ".wav",
    ]
)


def safe_name(name: str) -> str:
    """Produce one short filename compatible with both NTFS and Unix."""
    name = clean(unicodedata.normalize("NFKC", name))
    name = re.sub(r'[\n<>:"/\\|?*]', "_", name).strip(" .-")
    if not name:
        return "download.bin"
    if _RESERVED.fullmatch(name.partition(".")[0].rstrip()):
        name = "_" + name
    suffix = Path(name).suffix
    if len(suffix) > 12:
        suffix = ""
    stem = name.removesuffix(suffix).encode()[:150].decode(errors="ignore")
    return stem.rstrip(". ") + suffix


@contextmanager
def destination(directory: Path, name: str) -> Iterator[tuple[Path, BinaryIO]]:
    """Reserve an exclusive, private file. Pass the stream to Telethon, never its name."""
    directory = directory.expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    base = Path(safe_name(name))
    for index in range(1000):
        path = directory / (
            base.name if index == 0 else f"{base.stem} ({index}){base.suffix}"
        )
        try:
            fd = os.open(
                path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0),
                0o600,
            )
        except FileExistsError:
            continue
        try:
            with os.fdopen(fd, "wb") as stream:
                yield path, stream
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return
    raise FileExistsError("Слишком много файлов с этим именем")


def preview(path: Path, width: int = 64, height: int = 20) -> Text:
    from PIL import Image

    result = Text(no_wrap=True)
    with Image.open(path, formats=["JPEG", "PNG", "WEBP", "GIF", "BMP"]) as image:
        if image.width * image.height > 20_000_000:
            raise ValueError("Изображение слишком большое")
        image.thumbnail((width, 2 * height))
        rgb = image.convert("RGB")
        for y in range(0, image.height, 2):
            if y:
                result.append("\n")
            for x in range(image.width):
                top = "#{:02x}{:02x}{:02x}".format(*rgb.getpixel((x, y)))
                bottom = "#{:02x}{:02x}{:02x}".format(
                    *rgb.getpixel((x, min(y + 1, image.height - 1)))
                )
                result.append("▀", Style(color=top, bgcolor=bottom))
    return result


async def play(path: Path) -> None:
    """Play Ogg voice notes as local audio only, with mpv playlists disabled."""
    path = path.resolve(strict=True)
    with path.open("rb") as data:
        if data.read(4) != b"OggS":
            raise ValueError("Ожидается голосовое сообщение Ogg")
    executable = shutil.which("mpv")
    if not executable:
        raise FileNotFoundError("mpv")
    process = await asyncio.create_subprocess_exec(
        executable,
        "--no-config",
        "--no-video",
        "--no-terminal",
        "--no-ytdl",
        "--load-scripts=no",
        "--demuxer=lavf",
        "--demuxer-lavf-format=ogg",
        "--",
        str(path),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        if await process.wait():
            raise OSError("mpv")
    except asyncio.CancelledError:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise


def open_file(path: Path) -> None:
    path = path.resolve(strict=True)
    if not path.is_file() or path.suffix.casefold() not in _VIEWABLE:
        raise PermissionError("Открытие этого типа файлов запрещено")
    if sys.platform == "win32":
        os.startfile(str(path))
    else:
        subprocess.run(
            ["xdg-open", str(path)],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
