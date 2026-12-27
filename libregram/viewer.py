"""Image display for the timeline and modal viewer.

Call detect_mode before starting Textual. The graphics backend queries stdin once
on import, before Textual starts its own input thread. CLI commands never probe.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Awaitable, Callable
from functools import cache
from typing import Any

from PIL import Image
from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.containers import Container, Horizontal
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Button, Static

from .errors import describe


@cache
def _graphics() -> tuple[str, dict[str, type[Widget]], float]:
    try:
        return _load_graphics()
    except Exception:  # noqa: BLE001 - terminal backends raise platform-specific exceptions.
        # Cache the failure as well. Retrying while Textual reads stdin could
        # consume a user's keystrokes as terminal responses.
        return "halfcell", {}, 2.0


def _load_graphics() -> tuple[str, dict[str, type[Widget]], float]:
    # Importing textual_image.widget also caches the measured terminal cell size.
    from textual_image import renderable, widget
    from textual_image._terminal import get_cell_size

    class Kitty(widget.TGPImage, Renderable=renderable.TGPImage):
        def on_unmount(self) -> None:
            # Clearing the widget explicitly removes the virtual Kitty placement.
            self.image = None

    cell = get_cell_size()
    mode = {renderable.TGPImage: "kitty", renderable.SixelImage: "sixel"}.get(
        renderable.Image, "halfcell"
    )
    return mode, {"kitty": Kitty, "sixel": widget.SixelImage}, cell.height / cell.width


def detect_mode() -> str:
    """Prefer confirmed protocol support over terminal brand/version guesses."""
    env = os.environ
    term = env.get("TERM", "").lower()
    if "NO_COLOR" in env or term in {"dumb", "linux", "vt100", "cons25"}:
        return "unicode"
    if (
        sys.__stdin__
        and sys.__stdout__
        and sys.__stdin__.isatty()
        and sys.__stdout__.isatty()
    ):
        return _graphics()[0]
    if (
        any(env.get(key) for key in ("WT_SESSION", "VTE_VERSION", "COLORTERM"))
        or "256color" in term
    ):
        return "halfcell"
    return "unicode"


def _cells(image: Image.Image, width: int, height: int, color: bool) -> Text:
    """A display path with no terminal I/O even when native probing failed."""
    size = (width, 2 * height if color else height)
    pixels = image.resize(size, Image.Resampling.BILINEAR).convert(
        "RGB" if color else "L"
    )
    result = Text(no_wrap=True, overflow="crop")
    data = pixels.load()
    for y in range(height):
        if y:
            result.append("\n")
        if color:
            for x in range(width):
                top = "#{:02x}{:02x}{:02x}".format(*data[x, y * 2])
                bottom = "#{:02x}{:02x}{:02x}".format(*data[x, y * 2 + 1])
                result.append("▀", Style(color=top, bgcolor=bottom))
        else:
            result.append("".join(" ░▒▓█"[data[x, y] * 5 // 256] for x in range(width)))
    return result


def _fit(image: Image.Image, mode: str, width: int, height: int) -> tuple[int, int]:
    width, height = max(1, width), max(1, height)
    if mode == "kitty":
        # Kitty's row and column indices use a limited set of combining marks.
        width, height = min(256, width), min(256, height)
    aspect = _graphics()[2] if _graphics.cache_info().currsize else 2.0
    ratio = image.width * aspect / image.height
    return max(1, min(width, round(height * ratio))), max(
        1, min(height, round(width / ratio))
    )


def image_widget(image: Image.Image, mode: str, width: int, height: int) -> Widget:
    """Fit an already decoded PIL image into a bounding box given in cells."""
    if mode == "auto":
        mode = detect_mode()
    width, height = _fit(image, mode, width, height)
    return _widget_at_size(image, mode, width, height)


def _widget_at_size(image: Image.Image, mode: str, width: int, height: int) -> Widget:
    drivers = _graphics()[1] if mode in ("kitty", "sixel") else {}
    if mode in drivers:
        widget = drivers[mode](image)
    else:
        widget = Static(_cells(image, width, height, mode != "unicode"))
    widget.styles.width = width
    widget.styles.height = height
    return widget


class Viewer(ModalScreen[None]):
    """Fit by default. +/- zoom, arrows pan, 0 resets, O opens, Esc closes."""

    DEFAULT_CSS = """
    Viewer { background: $background; }
    Viewer #image-area { height: 1fr; align: center middle; overflow: hidden; }
    Viewer #image-tools { height: 1; align: center middle; background: $surface; }
    Viewer Button { height: 1; min-width: 3; width: auto; margin: 0 1; border: none; }
    Viewer #image-label { height: 1; width: auto; color: $text-muted; }
    Viewer.-small #image-label { display: none; }
    Viewer.-small Button { margin: 0; }
    """
    BINDINGS = (
        ("escape", "close", "Назад"),
        ("plus,equals", "scale(1)", "Увеличить"),
        ("minus", "scale(-1)", "Уменьшить"),
        ("0", "reset", "По размеру окна"),
        ("left", "pan(-1,0)", "Влево"),
        ("right", "pan(1,0)", "Вправо"),
        ("up", "pan(0,-1)", "Вверх"),
        ("down", "pan(0,1)", "Вниз"),
        ("o", "original", "Открыть оригинал"),
    )

    def __init__(
        self,
        image: Image.Image,
        mode: str,
        open_original: Callable[[], Awaitable[None]],
    ) -> None:
        super().__init__()
        self.image = image
        self.mode = detect_mode() if mode == "auto" else mode
        self.open_original = open_original
        self.zoom = 1.0
        self.cx = self.cy = 0.5
        self._last_frame: tuple[Any, ...] | None = None
        self._opening = False

    def compose(self) -> ComposeResult:
        yield Container(id="image-area")
        with Horizontal(id="image-tools"):
            yield Static(id="image-label")
            yield Button("−", id="smaller", compact=True)
            yield Button("+", id="larger", compact=True)
            yield Button("0", id="reset", compact=True)
            yield Button("O Оригинал", id="original", compact=True)
            yield Button("Esc", id="close", compact=True)

    def on_resize(self, event: events.Resize) -> None:
        self.set_class(event.size.width < 58, "-small")
        self.call_after_refresh(self._redraw)

    def on_mount(self) -> None:
        self.call_after_refresh(self._redraw)

    async def _redraw(self) -> None:
        if not self.is_mounted:
            return
        area = self.query_one("#image-area")
        width, height = area.content_size
        if not width or not height:
            return
        if self.mode == "kitty":
            width, height = min(width, 256), min(height, 256)
        # Crop the source before scaling. Even at 8x zoom no huge offscreen
        # bitmap or terminal placement is allocated.
        fit_w, fit_h = _fit(self.image, self.mode, width, height)
        w, h = max(1, round(fit_w * self.zoom)), max(1, round(fit_h * self.zoom))
        frac_x, frac_y = min(1, width / w), min(1, height / h)
        self.cx = min(1 - frac_x / 2, max(frac_x / 2, self.cx))
        self.cy = min(1 - frac_y / 2, max(frac_y / 2, self.cy))
        key = (width, height, self.zoom, self.cx, self.cy)
        if self._last_frame == key:
            return
        frame = self.image
        if frac_x < 1 or frac_y < 1:
            dw, dh = (
                max(1, round(frame.width * frac_x)),
                max(1, round(frame.height * frac_y)),
            )
            x = max(0, min(frame.width - dw, round(self.cx * frame.width - dw / 2)))
            y = max(0, min(frame.height - dh, round(self.cy * frame.height - dh / 2)))
            frame = frame.crop((x, y, x + dw, y + dh))
        picture = _widget_at_size(frame, self.mode, min(width, w), min(height, h))
        self.query_one("#image-label", Static).update(
            f"{self.image.width} × {self.image.height} · {self.zoom:.0%}"
        )
        await area.remove_children()
        await area.mount(picture)
        self._last_frame = key

    def action_scale(self, direction: int) -> None:
        self.zoom = min(8.0, max(0.25, self.zoom * 1.25**direction))
        self.call_after_refresh(self._redraw)

    def action_reset(self) -> None:
        self.zoom = 1.0
        self.cx = self.cy = 0.5
        self.call_after_refresh(self._redraw)

    def action_pan(self, x: int, y: int) -> None:
        self.cx += x * 0.2 / self.zoom
        self.cy += y * 0.2 / self.zoom
        self.call_after_refresh(self._redraw)

    def action_close(self) -> None:
        self.dismiss(None)

    def action_original(self) -> None:
        if not self._opening:
            self._opening = True
            self.run_worker(self._open())

    async def _open(self) -> None:
        try:
            await self.open_original()
        except Exception as exc:  # noqa: BLE001 - hide callback details.
            self.notify(describe(exc), severity="error", markup=False)
        finally:
            self._opening = False

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        match event.button.id:
            case "smaller":
                self.action_scale(-1)
            case "larger":
                self.action_scale(1)
            case "reset":
                self.action_reset()
            case "original":
                self.action_original()
            case "close":
                self.action_close()
