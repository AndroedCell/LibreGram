"""Terminal capability and viewer checks with synthetic in-memory images."""

import io
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image
from textual.app import App
from textual.widgets import Static

from libregram import viewer


@pytest.fixture
def picture() -> Image.Image:
    return Image.new("RGB", (800, 200), "#ff2200")


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ({"TERM": "linux"}, "unicode"),
        ({"TERM": "dumb"}, "unicode"),
        ({"NO_COLOR": "1", "VTE_VERSION": "7800"}, "unicode"),
        ({"VTE_VERSION": "7800"}, "halfcell"),
        ({"WT_SESSION": "windows-terminal"}, "halfcell"),
        ({"COLORTERM": "truecolor"}, "halfcell"),
    ],
)
def test_fallback_detection(monkeypatch, environment, expected):
    monkeypatch.setattr(viewer.sys, "__stdout__", io.StringIO())
    for key in ("TERM", "NO_COLOR", "VTE_VERSION", "WT_SESSION", "COLORTERM"):
        monkeypatch.delenv(key, raising=False)
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    assert viewer.detect_mode() == expected


def test_halfcell_and_unicode():
    picture = Image.new("RGB", (1, 2), "#ff2200")
    picture.putpixel((0, 1), (0, 0, 255))
    text = viewer._cells(picture, 1, 1, True)
    assert text.plain == "▀"
    assert text.spans[0].style.bgcolor.triplet.blue == 255
    assert text.spans[0].style.color.triplet.red == 255
    mono = viewer._cells(picture, 2, 1, False)
    assert not mono.spans and len(mono.plain) == 2
    assert isinstance(viewer.image_widget(picture, "unicode", 8, 4), Static)


@pytest.mark.parametrize("protocol", ["kitty", "sixel", None])
def test_terminal_probe_once(monkeypatch, protocol):
    tty = Mock()
    tty.isatty.return_value = True
    monkeypatch.setattr(viewer.sys, "__stdin__", tty)
    monkeypatch.setattr(viewer.sys, "__stdout__", tty)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    probe = Mock(return_value=(protocol, {}, 2.0))
    if protocol is None:
        probe.side_effect = OSError()
    monkeypatch.setattr(viewer, "_load_graphics", probe)
    viewer._graphics.cache_clear()
    try:
        assert viewer.detect_mode() == (protocol or "halfcell")
        assert viewer.detect_mode() == (protocol or "halfcell")
        probe.assert_called_once()
    finally:
        viewer._graphics.cache_clear()


@pytest.mark.parametrize("mode", ["kitty", "sixel"])
async def test_native_widget(monkeypatch, mode, picture):
    # Prevent all real terminal I/O, including on a developer's interactive TTY.
    terminal = io.StringIO()
    monkeypatch.setattr(viewer.sys, "__stdout__", terminal)
    drivers = viewer._graphics()[1]
    app = App()
    async with app.run_test() as pilot:
        widget = viewer.image_widget(picture, mode, 16, 4)
        assert isinstance(widget, drivers[mode])
        await app.mount(widget)
        await pilot.pause()
        assert 0 < widget.size.width <= 16 and 0 < widget.size.height <= 4
        if mode == "kitty":
            assert "\x1b_G" in terminal.getvalue()
            await widget.remove()
            assert "a=d" in terminal.getvalue()
        else:
            impl = widget.children[0]
            strips = impl.render_lines(impl.size.region)
            assert any("\x1bP" in part.text for strip in strips for part in strip)


async def test_viewer_zoom_pan_and_close(picture):
    callback = AsyncMock()
    app = App()
    async with app.run_test(size=(90, 25)) as pilot:
        screen = viewer.Viewer(picture, "halfcell", callback)
        await app.push_screen(screen)
        await pilot.pause()
        area = screen.query_one("#image-area")
        assert len(area.children) == 1
        assert area.children[0].size.width == area.size.width
        await pilot.press("plus", "right")
        assert screen.zoom > 1 and screen.cx > 0.5
        await pilot.press("minus", "0")
        assert screen.zoom == 1 and screen.cx == 0.5
        await pilot.resize_terminal(34, 12)
        await pilot.pause()
        assert area.children[0].size.width <= area.size.width
        callback.assert_not_called()
        await pilot.press("o")
        callback.assert_awaited_once()
        await pilot.press("escape")
        assert app.screen is not screen
