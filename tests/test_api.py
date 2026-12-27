from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from PIL import Image
from telethon import TelegramClient, events, functions, types

from libregram.api import API
from libregram.media import destination, open_file, preview, safe_name

NOW = datetime.now(UTC)


def message(mid: int = 7, **kwargs) -> types.Message:
    return types.Message(
        mid, types.PeerUser(5), date=NOW, message="Привет\x1b[2J", **kwargs
    )


def client() -> AsyncMock:
    result = AsyncMock()
    result.iter_dialogs = MagicMock()
    result.iter_messages = MagicMock()
    result.add_event_handler = MagicMock()
    result.get_entity.return_value = types.User(5, first_name="Аня\x1b")
    return result


@pytest.mark.asyncio
async def test_read_and_send() -> None:
    telegram = client()
    api = API(telegram)
    telegram.iter_messages.return_value.__aiter__.return_value = [message(), message(6)]
    chat = await api.resolve("@name")
    assert chat.title == "Аня"
    page = await api.history(chat.id, limit=2, before=8)
    telegram.iter_messages.assert_called_once_with(5, limit=2, offset_id=8, search=None)
    assert [m.id for m in page] == [7, 6]
    assert page[0].text == "Привет[2J"
    await api.mark_read(5, page[0].id)
    telegram.send_read_acknowledge.assert_awaited_once_with(5, max_id=7)
    telegram.send_message.return_value = message(out=True)
    assert (await api.send(5, "**Я**", reply_to=7)).out
    telegram.send_message.assert_awaited_once_with(
        5, "**Я**", reply_to=7, parse_mode=None
    )


@pytest.mark.asyncio
async def test_folder_rules_and_search() -> None:
    telegram = client()
    api = API(telegram)
    rule = types.DialogFilter(
        2,
        types.TextWithEntities("Личные", []),
        [],
        [types.InputPeerUser(1, 0)],
        [types.InputPeerUser(2, 0)],
        exclude_archived=True,
        non_contacts=True,
    )
    telegram.return_value = types.messages.DialogFilters(
        [types.DialogFilterDefault(), rule]
    )
    assert (await api.folders())[2] == "Личные"
    telegram.iter_dialogs.return_value.__aiter__.return_value = [
        SimpleNamespace(
            id=i,
            entity=types.User(i, first_name=f"ТЕСТ{i}"),
            archived=i in (1, 4),
            unread_count=1,
            is_group=False,
            is_channel=False,
        )
        for i in range(1, 6)
    ]
    result = await api.dialogs(limit=2, offset=1, folder=2, query="тест")
    assert [chat.id for chat in result] == [3, 5]


@pytest.mark.asyncio
async def test_check_peer_before_delete() -> None:
    telegram = client()
    telegram.get_messages.return_value = message()
    api = API(telegram)
    with pytest.raises(ValueError):
        await api.delete(6, 7)
    telegram.delete_messages.assert_not_awaited()
    await api.delete(5, 7)
    telegram.delete_messages.assert_awaited_once_with(5, [7], revoke=True)


@pytest.mark.asyncio
async def test_poll_and_reaction() -> None:
    telegram = client()
    api = API(telegram)
    poll = types.Poll(
        8,
        types.TextWithEntities("Как дела?", []),
        [types.PollAnswer(types.TextWithEntities("Отлично", []), b"option")],
        hash=9,
    )
    results = types.PollResults(
        results=[types.PollAnswerVoters(b"option", chosen=True, voters=3)]
    )
    item = message(media=types.MessageMediaPoll(poll, results))
    telegram.iter_messages.return_value.__aiter__.return_value = [item]
    telegram.get_messages.return_value = item
    value = (await api.search("дела"))[0]
    assert value.poll == ("Отлично (3) ✓",)
    await api.vote(5, 7, 0)
    assert telegram.await_args.args[0].options == [b"option"]
    with pytest.raises(ValueError):
        await api.vote(5, 7, -1)
    await api.react(5, 7, "❤")
    assert telegram.await_args.args[0].reaction[0].emoticon == "❤"


@pytest.mark.asyncio
async def test_new_message_and_network_error() -> None:
    telegram = client()
    api = API(telegram)
    callback = AsyncMock()
    api.listen(callback)
    handler, builder = telegram.add_event_handler.call_args_list[0].args
    assert isinstance(builder, events.NewMessage)
    await handler(SimpleNamespace(chat_id=5, message=message()))
    assert callback.await_args.args[:2] == ("new", 5)
    telegram.send_message.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        await api.send(5, "Отправить ровно один раз")
    telegram.send_message.assert_awaited_once()


@pytest.mark.asyncio
async def test_sponsored_bot_message() -> None:
    telegram = client()
    telegram.get_entity.return_value = types.User(5, first_name="Бот", bot=True)
    ad = types.SponsoredMessage(
        "https://t.me/", "Название", "Текст", "Открыть", random_id=b"ad"
    )
    telegram.return_value = types.messages.SponsoredMessages([ad], [], [])
    telegram.iter_messages.return_value.__aiter__.return_value = [message()]
    api = API(telegram)
    for _ in range(2):
        ad_message, post = await api.history(5)
        assert ad_message.id == 0 and ad.url in ad_message.text and post.id == 7
    telegram.assert_awaited_once()
    await api.view_ad(5)
    request = telegram.await_args.args[0]
    assert isinstance(request, functions.messages.ViewSponsoredMessageRequest)
    assert request.random_id == b"ad"
    ad.can_report = True
    telegram.return_value = True
    assert await api.report_ad(5, b"choice") == {}
    request = telegram.await_args.args[0]
    assert request.option == b"choice" and request.random_id == b"ad"


@pytest.mark.parametrize(
    "name",
    [
        "../file.txt",
        r"..\CON.jpg",
        "NUL",
        "lpt1.txt",
        "...",
        "x:y.mp3",
        ".bashrc",
        "◌" * 500 + ".md",
        "a\u202edoc\x1b[1m",
    ],
)
def test_safe_name(name: str) -> None:
    result = safe_name(name)
    assert result[0] not in ".- " and result.casefold() not in {"nul", "lpt1.txt"}
    assert not set("/\\:\x1b\u202e") & set(result)
    assert len(result.encode()) < 230


def test_exclusive_write_and_cleanup(tmp_path) -> None:
    original = tmp_path / "file.txt"
    original.write_bytes(b"original")
    with destination(tmp_path, original.name) as (path, stream):
        stream.write(b"new")
    assert path.read_bytes() == b"new"
    assert original.read_bytes() == b"original"
    with pytest.raises(TimeoutError), destination(tmp_path, "new.txt"):
        raise TimeoutError
    assert not (tmp_path / "new.txt").exists()
    app = tmp_path / "x.exe"
    app.touch()
    with pytest.raises(PermissionError):
        open_file(app)


@pytest.mark.asyncio
async def test_download_and_send(tmp_path) -> None:
    telegram = client()
    api = API(telegram)
    doc = types.Document(
        1,
        1,
        b"ref",
        NOW,
        "text/plain",
        4,
        2,
        [types.DocumentAttributeFilename("../привет.txt")],
    )
    msg = message(media=types.MessageMediaDocument(document=doc))
    telegram.get_messages.return_value = msg

    async def download(m, file, progress_callback):
        file.write(b"test")
        progress_callback(4, 4)
        return file

    telegram.download_media.side_effect = download
    callback = MagicMock()
    result = await api.download(5, 7, tmp_path, progress=callback)
    assert result.parent == tmp_path and result.read_bytes() == b"test"
    callback.assert_called_once_with(4, 4)
    telegram.send_file.return_value = msg
    assert (await api.send_file(5, result)).size == 4
    msg.media.ttl_seconds = 10
    with pytest.raises(ValueError):
        await api.download(5, 7, tmp_path)


def test_preview(tmp_path) -> None:
    path = tmp_path / "photo.png"
    Image.new("RGB", (4, 4), "red").save(path)
    assert preview(path).plain == "▀▀▀▀\n▀▀▀▀"


@pytest.mark.asyncio
async def test_link_label_and_domain() -> None:
    telegram = client()
    item = types.Message(
        7,
        types.PeerUser(5),
        date=NOW,
        message="Адрес example.org файл",
        entities=[
            types.MessageEntityTextUrl(0, 5, "https://example.org/path"),
            types.MessageEntityUrl(6, 11),
            types.MessageEntityTextUrl(18, 4, "file:///tmp/x"),
        ],
    )
    telegram.iter_messages.return_value.__aiter__.return_value = [item]
    [result] = await API(telegram).history(5)
    assert result.links == ("https://example.org/path", "https://example.org")
    assert result.text == item.message


class OfflineClient(TelegramClient):
    """Exercise real Telethon iterators and return values, replacing just RPC and peer lookup."""

    async def get_input_entity(self, entity):
        return types.InputPeerUser(5, 123)

    async def __call__(self, request, *args, **kwargs):
        user = types.User(5, first_name="Лена", access_hash=123)
        msg = message()
        if isinstance(request, functions.messages.GetDialogsRequest):
            dialog = types.Dialog(
                msg.peer_id, 7, 5, 5, 1, 0, 0, 0, types.PeerNotifySettings()
            )
            return types.messages.Dialogs([dialog], [msg], [], [user])
        if isinstance(request, functions.messages.GetHistoryRequest):
            assert request.limit == 3
            return types.messages.Messages([msg], [], [], [user])
        if isinstance(request, functions.messages.SendMessageRequest):
            assert request.message == "**Привет**" and not request.entities
            return types.UpdateShortSentMessage(8, 1, 1, NOW, out=True)
        if isinstance(request, functions.messages.ReadHistoryRequest):
            assert request.max_id == 7
            return True
        raise AssertionError(type(request))


@pytest.mark.asyncio
async def test_telethon_without_network() -> None:
    api = API(OfflineClient(None, 123, "0" * 32))
    [chat] = await api.dialogs()
    assert chat.id == 5 and chat.unread == 1
    [received] = await api.history(chat.id, limit=3)
    assert received.sender == "Лена"
    await api.mark_read(chat.id, received.id)
    sent = await api.send(chat.id, "**Привет**")
    assert sent.id == 8 and sent.out


@pytest.mark.asyncio
async def test_refresh_after_pin() -> None:
    telegram = client()
    api = API(telegram)
    callback = AsyncMock()
    api.listen(callback)
    telegram.get_messages.return_value = message(pinned=True)
    await api.pin(5, 7)
    kind, chat_id, updated = callback.await_args.args
    assert kind == "edit" and chat_id == 5 and updated.pinned
    telegram.get_messages.side_effect = TimeoutError()
    await api.react(5, 7, "❤")
    callback.assert_awaited_once()


@pytest.mark.asyncio
async def test_silent_upload(tmp_path, capsys, monkeypatch) -> None:
    from hachoir.core.log import log

    monkeypatch.setattr(log, "use_print", True)
    telegram = client()

    async def upload(*args, **kwargs):
        log.error("secret path")
        return message()

    telegram.send_file.side_effect = upload
    path = tmp_path / "secret.mp4"
    path.touch()
    await API(telegram).send_file(5, path)
    output = capsys.readouterr()
    assert not output.err and not output.out


@pytest.mark.asyncio
async def test_thumbnail_sizes_and_limits() -> None:
    telegram = client()
    api = API(telegram)
    photo = types.Photo(
        77,
        1,
        b"ref",
        NOW,
        [
            types.PhotoSize("s", 80, 80, 350),
            types.PhotoSize("m", 320, 280, 3000),
            types.PhotoSizeProgressive("x", 1280, 800, [2000, 12000]),
        ],
        2,
    )
    item = message(media=types.MessageMediaPhoto(photo=photo))
    telegram.get_messages.return_value = item

    async def fetch(m, file, thumb):
        file.write(thumb.encode())

    telegram.download_media.side_effect = fetch
    assert await api.thumbnail(5, 7, 320) == b"m"
    assert await api.thumbnail(5, 7, 1280) == b"x"
    telegram.download_media.reset_mock()
    photo.sizes = [types.PhotoSize("s", 1280, 720, 8 * 1024 * 1024 + 1)]
    with pytest.raises(ValueError):
        await api.thumbnail(5, 7, 640)
    item.noforwards = True
    with pytest.raises(PermissionError):
        await api.thumbnail(5, 7, 640)
    item.noforwards = False
    item.media.ttl_seconds = 7
    with pytest.raises(PermissionError):
        await api.thumbnail(5, 7, 640)
    telegram.download_media.assert_not_awaited()


@pytest.mark.asyncio
async def test_thumbnail_stickers_and_video() -> None:
    telegram = client()
    api = API(telegram)
    sticker = types.Document(
        1,
        1,
        b"ref",
        NOW,
        "image/webp",
        256,
        2,
        [types.DocumentAttributeSticker("alt", types.InputStickerSetEmpty())],
    )
    video = types.Document(
        2,
        1,
        b"ref",
        NOW,
        "video/mp4",
        50000000,
        2,
        [types.DocumentAttributeVideo(10, 640, 480)],
        thumbs=[types.PhotoSize("m", 320, 200, 1200)],
    )
    first = message(media=types.MessageMediaDocument(document=sticker))
    second = message(6, media=types.MessageMediaDocument(document=video))
    telegram.iter_messages.return_value.__aiter__.return_value = [first, second]
    page = await api.history(5)
    assert [entry.image for entry in page] == ["sticker", "video"]

    async def fetch(m, file, thumb):
        file.write((thumb or "original").encode())

    telegram.download_media.side_effect = fetch
    telegram.get_messages.return_value = first
    assert await api.thumbnail(5, 7, 160) == b"original"
    telegram.get_messages.return_value = second
    assert await api.thumbnail(5, 6, 320) == b"m"
    video.thumbs = None
    with pytest.raises(ValueError):
        await api.thumbnail(5, 6, 320)
