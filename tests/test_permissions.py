from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from telethon import TelegramClient, functions, types, utils

from libregram.api import API
from libregram.models import Chat
from libregram.permissions import apply_permissions

NOW = datetime.now(UTC)
PHOTO = types.ChatPhotoEmpty()
CHANNEL = -1000000000005


def group(**kw):
    return types.Chat(5, "Группа", PHOTO, 2, NOW, 1, **kw)


def channel(**kw):
    return types.Channel(5, "Канал", PHOTO, NOW, **kw)


NO_TEXT = types.ChatBannedRights(None, send_plain=True)
ADMIN = types.ChatAdminRights(delete_messages=True)


@pytest.mark.parametrize(
    ("entity", "kind", "blocked"),
    [
        (types.User(1), "private", False),
        (types.User(1, deleted=True), "private", True),
        (group(), "group", False),
        (group(left=True), "group", True),
        (group(default_banned_rights=NO_TEXT), "group", True),
        (group(admin_rights=ADMIN, default_banned_rights=NO_TEXT), "group", False),
        (channel(), "supergroup", False),
        (channel(megagroup=True), "supergroup", False),
        (channel(megagroup=True, forum=True), "forum", False),
        (channel(broadcast=True), "broadcast", True),
        (channel(broadcast=True, creator=True), "broadcast", False),
        (channel(broadcast=True, admin_rights=ADMIN), "broadcast", True),
        (
            channel(
                broadcast=True, admin_rights=types.ChatAdminRights(post_messages=True)
            ),
            "broadcast",
            False,
        ),
        (channel(megagroup=True, left=True, join_to_send=True), "supergroup", True),
        (channel(megagroup=True, left=True, join_to_send=False), "supergroup", False),
        (
            channel(
                megagroup=True,
                banned_rights=types.ChatBannedRights(None, send_media=True),
            ),
            "supergroup",
            False,
        ),
        (
            channel(
                megagroup=True,
                banned_rights=types.ChatBannedRights(
                    NOW - timedelta(hours=1), send_messages=True
                ),
            ),
            "supergroup",
            False,
        ),
        (
            channel(
                megagroup=True,
                banned_rights=types.ChatBannedRights(
                    NOW + timedelta(hours=1), send_messages=True
                ),
            ),
            "supergroup",
            True,
        ),
        (
            channel(
                megagroup=True,
                default_banned_rights=types.ChatBannedRights(
                    datetime.fromtimestamp(0, UTC), send_plain=True
                ),
            ),
            "supergroup",
            True,
        ),
    ],
)
def test_permissions(entity, kind, blocked):
    chat = Chat(utils.get_peer_id(entity), "Название")
    apply_permissions(chat, entity)
    assert chat.kind == kind
    assert bool(chat.blocked) == blocked


async def test_enrich_and_retry():
    telegram = AsyncMock()
    api = API(telegram)
    chat = Chat(CHANNEL, "Медленный чат", kind="supergroup")
    telegram.side_effect = TimeoutError()
    await api.enrich(chat)
    assert not chat.blocked
    telegram.side_effect = None
    full = SimpleNamespace(
        slowmode_seconds=30, slowmode_next_send_date=NOW, read_outbox_max_id=8
    )
    telegram.return_value = SimpleNamespace(
        chats=[channel(megagroup=True)], full_chat=full
    )
    await api.enrich(chat)
    assert (chat.slow, chat.next_send, chat.read_outbox) == (
        30,
        int(NOW.timestamp()),
        8,
    )
    full.boosts_unrestrict = full.boosts_applied = 2
    telegram.return_value.chats = [
        channel(megagroup=True, default_banned_rights=NO_TEXT)
    ]
    await api.enrich(chat)
    assert not chat.blocked and chat.slow == 0


async def test_group_service_and_reply():
    telegram = AsyncMock()
    api = API(telegram)
    telegram.iter_messages = MagicMock()
    telegram.iter_dialogs = MagicMock()
    peer = types.PeerChat(5)
    old = types.Message(1, peer, date=NOW, message="Текст\nоригинала")
    reply = types.Message(
        5,
        peer,
        from_id=types.PeerUser(7),
        date=NOW,
        message="Ответ",
        reply_to=types.MessageReplyHeader(reply_to_msg_id=1),
    )
    sent = types.Message(
        6,
        peer,
        date=NOW,
        out=True,
        message="Я",
        reply_to=types.MessageReplyHeader(reply_to_msg_id=5),
    )
    service = types.MessageService(
        7, peer, action=types.MessageActionChatAddUser([7]), date=NOW
    )
    telegram.iter_dialogs.return_value.__aiter__.return_value = [
        SimpleNamespace(
            entity=group(),
            dialog=SimpleNamespace(read_outbox_max_id=6),
            message=sent,
            unread_count=1,
        )
    ]
    telegram.iter_messages.return_value.__aiter__.return_value = [service, sent, reply]
    telegram.get_messages.return_value = [old]
    [chat] = await api.dialogs()
    assert chat.preview == "Вы: Я" and chat.kind == "group" and chat.id == -5
    notice, out, incoming = await api.history(chat.id)
    assert notice.text and out.read and out.reply_text == "Ответ"
    assert incoming.reply_text == "Текст оригинала" and incoming.sender_id == 7
    telegram.get_messages.assert_awaited_once_with(-5, ids=[1])


async def test_forum_topics():
    telegram = AsyncMock()
    api = API(telegram)
    peer = types.PeerChannel(5)
    topic = types.ForumTopic(
        22,
        NOW,
        peer,
        "Обсуждение",
        1,
        33,
        22,
        22,
        0,
        0,
        0,
        0,
        types.PeerUser(1),
        types.PeerNotifySettings(),
    )
    telegram.return_value = SimpleNamespace(topics=[topic, types.ForumTopicDeleted(99)])
    assert await api.topics(CHANNEL) == {22: "Обсуждение"}
    telegram.iter_messages = MagicMock()
    root = types.MessageService(
        22, peer, action=types.MessageActionTopicCreate("Обсуждение", 1), date=NOW
    )
    inside = types.Message(
        33,
        peer,
        date=NOW,
        message="В теме",
        reply_to=types.MessageReplyHeader(forum_topic=True, reply_to_msg_id=22),
    )
    telegram.iter_messages.return_value.__aiter__.return_value = [inside, root]
    first, last = await api.history(CHANNEL, topic=22, before=44)
    assert first.topic == last.topic == 22 and first.reply_to is None
    assert telegram.iter_messages.call_args.kwargs["reply_to"] == 22
    telegram.send_message.return_value = inside
    await api.send(CHANNEL, "В теме", topic=22)
    assert telegram.send_message.await_args.kwargs["reply_to"] == 22
    await api.send(CHANNEL, "Основная", topic=1)
    assert telegram.send_message.await_args.kwargs["reply_to"] is None
    telegram._get_response_message = MagicMock(
        return_value=types.Message(34, peer, date=NOW, message="Ответ", out=True)
    )
    telegram.get_messages.return_value = [inside]
    result = await api.send(CHANNEL, "Ответ", reply_to=33, topic=22)
    header = telegram.await_args.args[0].reply_to
    assert (header.reply_to_msg_id, header.top_msg_id) == (33, 22)
    assert result.reply_text == "В теме"
    await api.mark_read(CHANNEL, 34, topic=22)
    ack = telegram.await_args.args[0]
    assert (
        isinstance(ack, functions.messages.ReadDiscussionRequest) and ack.msg_id == 22
    )
    telegram.send_read_acknowledge.assert_not_awaited()


async def test_mentions():
    telegram = AsyncMock()
    telegram.iter_participants = MagicMock()
    telegram.iter_participants.return_value.__aiter__.return_value = [
        types.User(1, username="Anna"),
        types.User(2, username="nana"),
        types.User(3, username="android", deleted=True),
        types.User(4),
    ]
    assert await API(telegram).mentions(-5, "@an") == ["Anna"]


class ForumClient(TelegramClient):
    """Only TL requests are replaced. No transport or session file is created."""

    async def get_input_entity(self, entity):
        return types.InputPeerChannel(5, 123)

    async def __call__(self, request, *args, **kwargs):
        peer = types.PeerChannel(5)
        forum = channel(megagroup=True, forum=True, access_hash=123)
        user = types.User(7, first_name="Лена")
        msg = types.Message(
            33,
            peer,
            from_id=types.PeerUser(7),
            date=NOW,
            message="Вопрос",
            reply_to=types.MessageReplyHeader(forum_topic=True, reply_to_msg_id=22),
        )
        if isinstance(request, functions.messages.SearchRequest):
            assert request.top_msg_id == 22 and request.q == "Вопрос"
        elif isinstance(request, functions.messages.GetRepliesRequest):
            assert request.msg_id == 22
        elif isinstance(request, functions.channels.GetMessagesRequest):
            assert request.id[0] == 33
        elif isinstance(request, functions.messages.SendMessageRequest):
            assert (
                request.reply_to.top_msg_id == 22
                and request.reply_to.reply_to_msg_id == 33
            )
            reply = types.Message(
                34,
                peer,
                out=True,
                date=NOW,
                message=request.message,
                reply_to=types.MessageReplyHeader(
                    forum_topic=True, reply_to_msg_id=33, reply_to_top_id=22
                ),
            )
            return types.Updates(
                [
                    types.UpdateMessageID(34, request.random_id),
                    types.UpdateNewChannelMessage(reply, 2, 1),
                ],
                [user],
                [forum],
                NOW,
                1,
            )
        else:
            raise TypeError(type(request))
        return types.messages.Messages([msg], [], [forum], [user])


async def test_real_forum_iterators_offline():
    api = API(ForumClient(None, 123, "0" * 32))
    [msg] = await api.history(CHANNEL, topic=22, before=99)
    [found] = await api.history(CHANNEL, topic=22, query="Вопрос")
    assert msg.topic == found.topic == 22 and msg.sender == found.sender == "Лена"
    sent = await api.send(CHANNEL, "Ответ", topic=22, reply_to=33)
    assert sent.topic == 22 and sent.reply_to == 33 and sent.reply_text == "Вопрос"
