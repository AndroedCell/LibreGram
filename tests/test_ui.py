from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from textual.widgets import Input, OptionList

from libregram.config import Config
from libregram.dialogs import Dialog
from libregram.models import Chat, Message
from libregram.ui import LibreGram


def make(id=1, text="Здравствуйте"):
    return Message(id, 7, "Иван", text, datetime.now(UTC))


@pytest.fixture
def cfg(tmp_path):
    return Config(tmp_path / "cfg" / "config.toml", tmp_path / "data")


@pytest.fixture
def online(cfg):
    cfg.api_id = 123
    cfg.api_hash = "a" * 32
    with (
        patch("libregram.login.Session") as session,
        patch("libregram.login.API") as api,
    ):
        session.return_value.connect = AsyncMock(return_value=True)
        session.return_value.close = AsyncMock()
        backend = api.return_value
        backend.dialogs = AsyncMock(
            return_value=[Chat(8, "Друзья"), Chat(7, "Иван", 3)]
        )
        backend.history = AsyncMock(return_value=[make(2), make()])
        backend.send = AsyncMock(return_value=make(3, "Привет\nмир"))
        backend.mark_read = AsyncMock()
        backend.typing = AsyncMock()
        backend.enrich = AsyncMock()
        yield LibreGram(cfg), backend


async def test_chat(online):
    app, api = online
    async with app.run_test(size=(100, 30)) as p:
        await p.pause()
        assert app.left.option_count == 2
        await p.press("down", "enter")
        await p.pause()
        assert app.chat.id == 7
        api.mark_read.assert_awaited_once_with(7, 2)
        assert app.focused is app.editor
        await p.press(*"Привет", "ctrl+j", *"мир")
        assert app.editor.text == "Привет\nмир"
        await p.press("enter")
        await p.pause()
        api.send.assert_awaited_once_with(7, "Привет\nмир", reply_to=None)
        assert app.history.option_count == 3
        await p.resize_terminal(45, 14)
        await p.pause()
        assert not app.left.display
        await p.press("escape")
        assert app.left.display and not app.right.display
        await p.press("tab")
        assert app.focused is app.history
        await p.resize_terminal(110, 32)
        await p.pause()
        assert app.right.display and app.left.display
        await p.press("up", "enter")
        await p.pause()
        assert isinstance(app.screen, Dialog)
        await p.press("enter")
        await p.pause()
        assert app.mode == ("reply", 2)
        await p.press("escape")
        assert not app.mode


async def test_intro(cfg):
    app = LibreGram(cfg)
    async with app.run_test() as p:
        await p.pause()
        assert isinstance(app.focused, Input)
        await p.press("escape")
        await p.pause()
        await p.press("f1")
        await p.pause()
        assert isinstance(app.screen, Dialog)


async def test_errors(online):
    app, api = online
    api.history.side_effect = ConnectionError("PRIVATE")
    async with app.run_test() as p:
        await p.press("enter")
        await p.pause()
        assert "сети" in str(app.state_line.content)
        assert "PRIVATE" not in str(app.state_line.content)
        await p.press("ctrl+s")
        await p.pause()
        assert isinstance(app.focused, OptionList)


async def test_qr_login(online):
    app, api = online
    import asyncio

    from libregram.login import Session

    session = Session.return_value
    session.connect.return_value = False
    session.qr = AsyncMock(return_value="tg://login?token=fake")
    ready = asyncio.Event()
    session.wait_qr = ready.wait
    async with app.run_test() as p:
        await p.pause()
        await p.press("down", "enter")
        await p.pause()
        assert app.screen.qr
        ready.set()
        await p.pause()
        assert app.api is api
        assert app.focused is app.left


async def test_password_flow(online):
    from libregram.login import Session, SessionPasswordNeededError

    app, api = online
    session = Session.return_value
    session.connect.return_value = False
    session.phone = AsyncMock()
    session.code = AsyncMock(side_effect=SessionPasswordNeededError(None))
    session.password = AsyncMock()
    async with app.run_test() as p:
        await p.pause()
        await p.press("enter")
        for n, value in enumerate(["+123456", "12345", "private"]):
            await p.pause()
            assert app.focused.password is bool(n)
            app.focused.value = value
            await p.press("enter")
        await p.pause()
        assert app.api is api
        session.password.assert_awaited_once_with("private")
        assert "private" not in app.cfg.path.read_text()


async def test_events_and_pagination(online):
    app, api = online
    api.view_ad = AsyncMock()
    api.history.return_value = [make(0, "Реклама"), make(105)]
    async with app.run_test() as p:
        await p.press("down", "enter")
        await p.pause()
        api.view_ad.assert_awaited_once_with(7)
        await app.receive("new", 7, make(106))
        await app.receive("edit", 7, make(106, "правка"))
        assert app.messages[-1].text == "правка"
        await app.receive("new", 8, make(2))
        assert app.chats[0].unread == 1
        for i in (105, 65, 25):
            api.history.return_value = [
                make(j) for j in range(i - 1, max(0, i - 41), -1)
            ]
            await p.press("ctrl+p")
            await p.pause()
            api.history.assert_awaited_with(7, limit=40, before=i, query="")
        assert app.messages[0].id == 1
        assert len(app.messages) <= 120


async def test_keys(online):
    app, _ = online
    app.cfg.keys["settings"] = "f8"
    app.cfg.vim = True
    app = LibreGram(app.cfg)
    async with app.run_test() as p:
        await p.press("j", "enter")
        await p.pause()
        assert app.chat.id == 7
        initial = app.theme
        await p.press("f3")
        assert app.theme != initial
        await p.press("f8")
        await p.pause()
        assert isinstance(app.screen, Dialog)


async def test_edit_and_delete(online):
    app, api = online
    msg = make(2, "Вчера")
    msg.out = True
    api.history.return_value = [msg]
    api.edit = AsyncMock(return_value=make(2, "Вчера!"))
    api.delete = AsyncMock()
    async with app.run_test() as p:
        await p.press("down", "enter")
        await p.pause()
        await app.message_action("edit", msg, [])
        await p.press("!", "enter")
        await p.pause()
        api.edit.assert_awaited_once_with(7, 2, "Вчера!")
        for confirm in (False, True):
            app.launch(lambda: app.message_action("delete", msg, []))
            await p.pause()
            if confirm:
                await p.press("down", "enter")
            else:
                await p.press("enter")
            await p.pause()
            assert api.delete.await_count == int(confirm)
        assert app.messages == []


async def test_realtime_unknown_chat(online):
    app, api = online
    async with app.run_test() as p:
        await p.pause()
        api.dialogs.return_value = [Chat(9, "Новый"), *app.chats]
        await app.receive("new", 9, make())
        await p.pause(0.5)
        assert app.left.option_count == 3
        assert app.left.highlighted == 1


async def test_full_group_layout(online):
    app, api = online
    api.dialogs.return_value = [Chat(-9, "Группа", kind="supergroup")]
    api.history.return_value = [make(i, "Привет! " * 20) for i in range(40, 0, -1)]
    api.enrich.side_effect = TimeoutError()
    async with app.run_test(size=(90, 24)) as p:
        await p.press("enter")
        for size in [(90, 24), (46, 13), (110, 32)]:
            await p.resize_terminal(*size)
            await p.pause()
            assert app.editor.region.bottom <= app.right.region.bottom
            assert app.editor.region.y >= app.history.region.bottom
            assert app.editor.region.height >= 3
            assert not app.editor.disabled
        await p.press("r", "enter")
        api.send.assert_awaited_once_with(-9, "r", reply_to=None)


async def test_read_only_group(online):
    app, api = online
    api.dialogs.return_value = [Chat(-9, "Группа", kind="group", blocked="Запрещено")]
    async with app.run_test() as p:
        await p.press("enter")
        await p.pause()
        assert app.editor.read_only and app.editor.display
        assert "Запрещено" in str(app.editor.border_title)
        await p.press("a", "enter")
        api.send.assert_not_awaited()


async def test_slow_mode(online):
    from telethon.errors import SlowModeWaitError

    app, api = online
    api.send.side_effect = SlowModeWaitError(None, capture=60)
    async with app.run_test() as p:
        await p.press("enter", "x", "enter")
        await p.pause()
        assert "через" in str(app.editor.border_title)
        assert app.editor.text == "x"
        await p.press("enter")
        assert api.send.await_count == 1


async def test_topic_reply_and_mentions(online):
    app, api = online
    api.dialogs.return_value = [Chat(7, "Форум", kind="forum")]
    api.topics = AsyncMock(return_value={9: "Тема"})
    api.mentions = AsyncMock(return_value=["alex", "alexey"])
    async with app.run_test() as p:
        await p.press("enter", "ctrl+t")
        await p.pause()
        await p.press("down", "enter")
        await p.pause()
        assert app.topic == 9
        api.mark_read.assert_awaited_with(7, 2, topic=9)
        await p.press("escape", "tab", "r")
        await p.pause()
        assert app.mode == ("reply", 2)
        assert "Здравствуйте" in str(app.editor.border_title)
        await p.press("@", "a")
        await p.pause(0.4)
        assert app.candidates == ("alex", "alexey")
        await p.press("down", "tab")
        assert app.editor.text == "@alexey "
        await p.press("enter")
        await p.pause()
        api.send.assert_awaited_once_with(7, "@alexey ", reply_to=2, topic=9)


async def test_reply_click_and_receipt(online):
    from telethon import events, types

    app, api = online
    reply, original = api.history.return_value
    original.out = True
    original.text = "Исходный"
    reply.reply_to = original.id
    async with app.run_test() as p:
        await p.press("down", "enter")
        await p.pause()
        h = app.history
        assert "Исходный" in str(h.options[1].prompt)
        await app.receipt(events.MessageRead.Event(types.PeerUser(7), 1, True))
        await p.pause()
        assert "✓✓" in str(h.options[0].prompt)
        await p.click("#history", offset=(4, h._index_to_line[1] + 3))
        await p.pause()
        assert h.highlighted == 0
        assert len(app.screen_stack) == 1


async def test_visible_thumbnails(online):
    import asyncio
    from io import BytesIO

    from PIL import Image

    from libregram.viewer import Viewer

    app, api = online
    app.image_mode = "halfcell"
    data = BytesIO()
    Image.new("RGB", (30, 20), "blue").save(data, format="PNG")
    gate = asyncio.Event()

    async def thumbnail(*args):
        await gate.wait()
        return data.getvalue()

    api.thumbnail = AsyncMock(side_effect=thumbnail)
    batch = [make(i) for i in range(40, 0, -1)]
    for msg in batch:
        msg.image = "photo"
        msg.media = "Фото"
    api.history.return_value = batch
    async with app.run_test(size=(95, 24)) as p:
        await p.press("down", "enter")
        await p.pause(0.3)
        h = app.history
        old = h.scroll_y
        assert old > 100
        gate.set()
        await p.pause(0.45)
        assert h.scroll_y == old
        assert 0 < api.thumbnail.await_count <= 2
        assert all(c.args[1] >= 39 for c in api.thumbnail.await_args_list)
        tile = list(app.viewport.tiles.values())[-1]
        assert tile.children and "▀" in str(tile.children[0].content)
        assert tile.region.bottom <= h.region.bottom
        await p.click(tile, offset=(2, 1))
        await p.pause()
        assert isinstance(app.screen, Viewer)
        await p.press("escape")
        h.scroll_home(animate=False)
        await p.pause(0.4)
        assert any(c.args[1] == 1 for c in api.thumbnail.await_args_list)
        assert len(app.viewport.tiles) <= 2
        assert list(app.cache.directory.glob("*.png"))
        await app.cache.clear()
        assert not list(app.cache.directory.glob("*.png"))


async def test_no_autoload(online):
    app, api = online
    app.cfg.autoload = False
    api.thumbnail = AsyncMock()
    api.history.return_value[0].image = "video"
    async with app.run_test() as p:
        await p.press("down", "enter")
        await p.pause(0.2)
        api.thumbnail.assert_not_called()
        assert not app.viewport.tiles


async def test_compact_preview_and_uppercase_reply(online):
    app, api = online
    api.dialogs.return_value = [
        Chat(7, "Группа", preview="Длинный текст " * 12, kind="group")
    ]
    async with app.run_test(size=(90, 24)) as p:
        await p.pause()
        assert app.left._heights[0] == 2
        await p.press("enter", "escape", "tab", "R")
        await p.pause()
        assert app.mode == ("reply", 2)
        assert app.editor.has_focus


async def test_offscreen_reply(online):
    app, api = online
    reply = make(110, "Ответ")
    reply.reply_to = 6
    reply.reply_text = "Давнее сообщение"
    api.history.return_value = [reply]
    async with app.run_test() as p:
        await p.press("down", "enter", "escape", "tab")
        await p.pause()
        assert "Давнее сообщение" in str(app.history.options[0].prompt)
        api.history.return_value = [make(6, "Давнее сообщение")]
        await p.press("g")
        await p.pause()
        assert app.selected().id == 6
        api.history.assert_awaited_with(7, limit=40, before=7, query="")


def test_stable_group_colors():
    from libregram.timeline import sender_color

    first = make()
    first.sender_id = 11
    second = make()
    second.sender_id = 12
    color = sender_color(first, True)
    first.sender = "Новое имя"
    assert sender_color(first, True) == color
    assert sender_color(second, True) != color
