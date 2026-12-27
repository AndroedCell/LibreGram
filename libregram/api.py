"""Telethon boundary. Dialog IDs are *marked* peer IDs, including for channels."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

from hachoir.core.log import log as hachoir_log
from telethon import TelegramClient, errors, events, functions, types, utils
from telethon.tl.custom import Dialog
from telethon.tl.custom import Message as TelegramMessage

from .models import Chat, Message
from .permissions import apply_permissions
from .security import clean

Peer = str | int
Listener = Callable[[str, int, Message | None], Awaitable[None]]
Progress = Callable[[int, int], Awaitable[None] | None]
_MAX_IMAGE = 8 * 1024 * 1024


class _Thumbnail(BytesIO):
    def write(self, data: bytes) -> int:
        if self.tell() + len(data) > _MAX_IMAGE:
            raise ValueError("Превью слишком большое")
        return super().write(data)


def _thumb(m: TelegramMessage, quality: int) -> str | None:
    # Prefer actual image sizes. Never select a video, a path-only SVG
    # placeholder, or an entire document just because no thumbnail exists.
    if m.photo:
        sizes = m.photo.sizes
    elif m.document:
        doc = m.document
        if (
            m.sticker
            and doc.mime_type in {"image/webp", "image/png"}
            and 0 < doc.size <= _MAX_IMAGE
        ):
            return None
        sizes = doc.thumbs
    else:
        raise ValueError("Нет изображения")
    choices = []
    for size in sizes or []:
        if isinstance(size, types.PhotoSize):
            length = size.size
        elif isinstance(size, types.PhotoSizeProgressive):
            length = max(size.sizes, default=0)
        elif isinstance(size, (types.PhotoStrippedSize, types.PhotoCachedSize)):
            length = len(size.bytes)
        else:
            continue
        if 0 < length <= _MAX_IMAGE:
            edge = max(getattr(size, "w", 0), getattr(size, "h", 0))
            choices.append((edge, length, size.type))
    if not choices:
        raise ValueError("Нет подходящего превью")
    choices.sort()
    return next((name for edge, _, name in choices if edge >= quality), choices[-1][2])


def _title(entity: Any) -> str:
    if getattr(entity, "is_self", False):
        return "Избранное"
    return clean(utils.get_display_name(entity)).replace("\n", " ").strip() or str(
        entity.id
    )


def _text(value: Any) -> str:
    return clean(getattr(value, "text", value) or "")


def _links(m: TelegramMessage) -> tuple[str, ...]:
    """Extract both linked labels and bare domains tagged by Telegram."""
    links: dict[str, None] = {}
    if not m.entities or getattr(m.media, "ttl_seconds", None):
        return ()
    for entity, visible in m.get_entities_text(
        (types.MessageEntityUrl, types.MessageEntityTextUrl)
    ):
        url = getattr(entity, "url", visible)
        if not url or clean(url) != url or "\\" in url or any(c.isspace() for c in url):
            continue
        try:
            if not urlsplit(url).scheme:
                url = "https://" + url
            parsed = urlsplit(url)
            if (
                parsed.scheme in {"http", "https"}
                and parsed.hostname
                and parsed.username is None
            ):
                links[url] = None
        except ValueError:
            continue
    return tuple(links)


def _snippet(m: Message) -> str:
    return " ".join((m.text or m.media).split())[:120]


def _image(m: TelegramMessage) -> str:
    if getattr(m.media, "ttl_seconds", None) or m.web_preview:
        return ""
    if m.sticker:
        return "sticker"
    if m.video:
        return "video"
    if m.photo or (m.document and (m.document.mime_type or "").startswith("image/")):
        return "photo"
    return ""


def _message(m: TelegramMessage) -> Message:
    text = m.raw_text or ""
    attachment, size = "", 0
    choices: tuple[str, ...] = ()
    if getattr(m.media, "ttl_seconds", None):
        text = "[Самоуничтожающееся вложение]"
    elif m.poll:
        poll = m.poll.poll
        text = ("Опрос завершён: " if poll.closed else "Опрос: ") + _text(poll.question)
        counts = {r.option: r for r in m.poll.results.results or []}
        options = []
        for answer in poll.answers:
            result = counts.get(answer.option)
            label = _text(answer.text)
            if result and result.voters is not None:
                label += f" ({result.voters})"
            if result and result.chosen:
                label += " ✓"
            options.append(label)
        choices = tuple(options)
    elif m.file and not m.web_preview:
        kind = (
            "Стикер"
            if m.sticker
            else "Фото"
            if m.photo
            else "Видео"
            if m.video
            else "Голосовое"
            if m.voice
            else "Файл"
        )
        attachment = kind + (" · " + m.file.name if m.file.name else m.file.ext or "")
        size = m.file.size or 0
    elif isinstance(m.action, types.MessageActionTopicCreate):
        text = f"Новая тема: {m.action.title}"
    elif m.action:
        text = text or "[Событие чата]"
    elif m.media and not m.web_preview:
        attachment = "Вложение"
    reactions = []
    for item in getattr(m.reactions, "results", []) or []:
        label = getattr(
            item.reaction,
            "emoticon",
            "★" if isinstance(item.reaction, types.ReactionPaid) else "•",
        )
        reactions.append(f"{label} {item.count}")
    sender = m.sender or m.chat
    header = m.reply_to
    reply = getattr(header, "reply_to_msg_id", None)
    reply_peer = getattr(header, "reply_to_peer_id", None)
    if reply_peer and utils.get_peer_id(reply_peer) != m.chat_id:
        reply = None
    topic = None
    if getattr(header, "forum_topic", False):
        topic = header.reply_to_top_id or reply
        if reply == topic:
            reply = None
    elif isinstance(m.action, types.MessageActionTopicCreate):
        topic = m.id
    elif getattr(m.chat, "forum", False):
        topic = 1
    return Message(
        m.id,
        m.chat_id,
        "Вы" if m.out else _title(sender) if sender else str(m.sender_id or m.chat_id),
        clean(text),
        m.date,
        bool(m.out),
        clean(attachment).replace("\n", " "),
        size,
        choices,
        reply,
        clean("  ".join(reactions)),
        bool(m.pinned),
        _links(m),
        bool(
            m.noforwards
            or getattr(m.chat, "noforwards", False)
            or getattr(m.media, "ttl_seconds", None)
        ),
        sender_id=m.sender_id,
        reply_text=clean(getattr(header, "quote_text", None) or "")[:120],
        image=_image(m),
        image_id=getattr(m.photo or m.document, "id", 0) or 0,
        topic=topic,
    )


def _in_folder(d: Dialog, folder: Any) -> bool:
    if d.id in map(utils.get_peer_id, getattr(folder, "exclude_peers", [])):
        return False
    if d.id in map(utils.get_peer_id, folder.pinned_peers + folder.include_peers):
        return True
    if d.archived and getattr(folder, "exclude_archived", False):
        return False
    if not (d.unread_count or d.dialog.unread_mark) and getattr(
        folder, "exclude_read", False
    ):
        return False
    if getattr(folder, "exclude_muted", False) and not d.unread_mentions_count:
        until = d.dialog.notify_settings.mute_until
        if until and until.timestamp() > datetime.now(UTC).timestamp():
            return False
    if d.is_group:
        key = "groups"
    elif d.is_channel:
        key = "broadcasts"
    elif getattr(d.entity, "bot", False):
        key = "bots"
    else:
        key = "contacts" if getattr(d.entity, "contact", False) else "non_contacts"
    return bool(getattr(folder, key, False))


class API:
    def __init__(self, client: TelegramClient):
        self.client = client
        self._listener: Listener | None = None
        self._filters: dict[int, Any] = {}
        self._eligible: OrderedDict[int, bool] = OrderedDict()
        self._outbox: dict[int, int] = {}
        self._ads: OrderedDict[int, tuple[float, types.SponsoredMessage | None]] = (
            OrderedDict()
        )

    def _remember(self, entity: Any) -> int:
        peer = utils.get_peer_id(entity)
        self._eligible[peer] = bool(
            getattr(entity, "broadcast", False) or getattr(entity, "bot", False)
        )
        if len(self._eligible) > 512:
            old, _ = self._eligible.popitem(last=False)
            self._outbox.pop(old, None)
        return peer

    def _chat(self, entity: Any, dialog: Dialog | None = None) -> Chat:
        chat = Chat(self._remember(entity), _title(entity))
        apply_permissions(chat, entity)
        if dialog:
            chat.unread = dialog.unread_count
            chat.read_outbox = (
                getattr(getattr(dialog, "dialog", None), "read_outbox_max_id", 0) or 0
            )
            self._outbox[chat.id] = chat.read_outbox
            last = getattr(dialog, "message", None)
            if last and not isinstance(last, types.MessageEmpty):
                msg = _message(last)
                chat.preview = ("Вы: " if msg.out else "") + _snippet(msg)
        return chat

    async def resolve(self, peer: Peer) -> Chat:
        entity = await self.client.get_entity(peer)
        return self._chat(entity)

    async def enrich(self, chat: Chat) -> None:
        """Fetch details only for the active chat; preserve cached rights on network failure."""
        try:
            if chat.kind in {"supergroup", "forum", "broadcast"}:
                result = await self.client(
                    functions.channels.GetFullChannelRequest(chat.id)
                )
                full = result.full_chat
            elif chat.kind == "group":
                result = await self.client(
                    functions.messages.GetFullChatRequest(-chat.id)
                )
                full = result.full_chat
            elif chat.id not in self._outbox:
                peer = await self.client.get_input_entity(chat.id)
                result = await self.client(
                    functions.messages.GetPeerDialogsRequest(
                        [types.InputDialogPeer(peer)]
                    )
                )
                if result.dialogs:
                    chat.read_outbox = result.dialogs[0].read_outbox_max_id
                    if chat.id in self._eligible:
                        self._outbox[chat.id] = chat.read_outbox
                return
            else:
                chat.read_outbox = max(chat.read_outbox, self._outbox[chat.id])
                return
            for entity in result.chats:
                if utils.get_peer_id(entity) == chat.id and not getattr(
                    entity, "min", False
                ):
                    apply_permissions(chat, entity, full)
                    self._outbox[self._remember(entity)] = chat.read_outbox
                    break
        except (OSError, errors.RPCError, ValueError):
            return

    async def folders(self) -> dict[int, str]:
        result = await self.client(functions.messages.GetDialogFiltersRequest())
        self._filters = {f.id: f for f in result.filters if hasattr(f, "id")}
        return {
            0: "Основные",
            1: "Архив",
            **{
                key: _text(f.title).replace("\n", " ")
                for key, f in self._filters.items()
            },
        }

    async def dialogs(
        self,
        limit: int = 50,
        offset: int = 0,
        folder: int | None = None,
        query: str = "",
    ) -> list[Chat]:
        if limit < 1 or offset < 0:
            raise ValueError("Неверные параметры страницы")
        custom = folder not in (None, 0, 1)
        if custom and folder not in self._filters:
            await self.folders()
        rule = self._filters[folder] if custom else None
        result: list[Chat] = []
        query = query.casefold().lstrip("@")
        async for item in self.client.iter_dialogs(
            limit=None if query or custom else offset + limit,
            folder=None if custom else folder,
            ignore_migrated=True,
        ):
            if rule and not _in_folder(item, rule):
                continue
            name = _title(item.entity)
            username = getattr(item.entity, "username", None) or ""
            if (
                query
                and query not in name.casefold()
                and query not in username.casefold()
            ):
                continue
            if offset:
                offset -= 1
                continue
            result.append(self._chat(item.entity, item))
            if len(result) == limit:
                break
        return result

    async def topics(self, peer: Peer) -> dict[int, str]:
        result = await self.client(
            functions.messages.GetForumTopicsRequest(
                peer, offset_date=None, offset_id=0, offset_topic=0, limit=100
            )
        )
        return {
            t.id: ("[Закрыто] " if t.closed else "") + clean(t.title).replace("\n", " ")
            for t in result.topics
            if isinstance(t, types.ForumTopic) and not t.hidden
        }

    async def mentions(self, peer: Peer, query: str) -> list[str]:
        query = query.lstrip("@").casefold()
        names = []
        async for user in self.client.iter_participants(peer, search=query, limit=40):
            name = user.username
            if name and name.casefold().startswith(query) and not user.deleted:
                names.append(clean(name))
                if len(names) == 10:
                    break
        return names

    async def fill_replies(self, messages: list[Message]) -> None:
        """One batched lookup at most, and only when a reply target is off-page."""
        if not messages:
            return
        originals = {m.id: _snippet(m) for m in messages}
        needed = {m.reply_to for m in messages if m.reply_to and not m.reply_text}
        missing = needed.difference(originals)
        if missing:
            peer = messages[0].chat_id
            try:
                batch = await self.client.get_messages(peer, ids=sorted(missing)[:100])
                for raw in batch:
                    if raw and raw.chat_id == peer and raw.id in missing:
                        originals[raw.id] = _snippet(_message(raw))
            except (OSError, errors.RPCError, ValueError):
                pass
        for msg in messages:
            if msg.reply_to and not msg.reply_text:
                msg.reply_text = originals.get(msg.reply_to, "")

    async def _topic_search(
        self, peer: Peer, topic: int, query: str, before: int, limit: int
    ) -> list[Message]:
        # Telethon's iter_messages ignores search when reply_to is supplied.
        target = await self.client.get_input_entity(peer)
        found = await self.client(
            functions.messages.SearchRequest(
                target,
                q=query,
                top_msg_id=topic,
                filter=types.InputMessagesFilterEmpty(),
                min_date=None,
                max_date=None,
                offset_id=before,
                add_offset=0,
                limit=limit,
                max_id=0,
                min_id=0,
                hash=0,
            )
        )
        entities = {utils.get_peer_id(e): e for e in (*found.users, *found.chats)}
        messages = []
        for raw in found.messages:
            if not isinstance(raw, types.MessageEmpty):
                raw._finish_init(self.client, entities, target)
                messages.append(_message(raw))
        return messages

    async def history(
        self,
        peer: Peer,
        limit: int = 40,
        before: int = 0,
        query: str = "",
        topic: int | None = None,
    ) -> list[Message]:
        if not before and not query and peer not in self._eligible:
            peer = (await self.resolve(peer)).id
        if topic and query:
            messages = await self._topic_search(peer, topic, query, before, limit)
        else:
            messages = [
                _message(m)
                async for m in self.client.iter_messages(
                    peer,
                    limit=limit,
                    offset_id=before,
                    search=query or None,
                    **({"reply_to": topic} if topic else {}),
                )
                if not isinstance(m, types.MessageEmpty)
            ]
        for m in messages:
            m.read = m.out and m.id <= self._outbox.get(m.chat_id, 0)
            m.topic = m.topic or topic
        await self.fill_replies(messages)
        if not before and not query and self._eligible.get(peer):
            ad = await self._sponsored(peer)
            if ad:
                messages.insert(0, ad)
        return messages

    async def search(self, query: str, limit: int = 40) -> list[Message]:
        if not query.strip():
            raise ValueError("Пустой запрос")
        return [
            _message(m)
            async for m in self.client.iter_messages(None, limit=limit, search=query)
        ]

    async def send(
        self,
        peer: Peer,
        text: str,
        reply_to: int | None = None,
        topic: int | None = None,
    ) -> Message:
        thread = topic if topic != 1 else None
        if thread and reply_to and thread != reply_to:
            target = await self.client.get_input_entity(peer)
            request = functions.messages.SendMessageRequest(
                target,
                text,
                reply_to=types.InputReplyToMessage(reply_to, top_msg_id=thread),
            )
            updates = await self.client(request)
            if isinstance(updates, types.UpdateShortSentMessage):
                raw = types.Message(
                    updates.id,
                    utils.get_peer(target),
                    message=text,
                    date=updates.date,
                    out=True,
                    media=updates.media,
                    entities=updates.entities,
                )
            else:
                raw = self.client._get_response_message(request, updates, target)
        else:
            raw = await self.client.send_message(
                peer, text, reply_to=reply_to or thread, parse_mode=None
            )
        result = _message(raw)
        result.topic = result.topic or topic
        if reply_to:
            result.reply_to = reply_to
            await self.fill_replies([result])
        return result

    async def _get(self, peer: Peer, mid: int) -> TelegramMessage:
        # Non-channel message IDs are account-wide; Telethon cannot always
        # verify the supplied destination when retrieving or deleting by ID.
        if mid <= 0:
            raise ValueError("Недоступное сообщение")
        chat_id = peer if isinstance(peer, int) else await self.client.get_peer_id(peer)
        message = await self.client.get_messages(chat_id, ids=mid)
        if not message or message.chat_id != chat_id:
            raise ValueError("Сообщение недоступно в этом чате")
        return message

    async def mark_read(self, peer: Peer, mid: int, topic: int | None = None) -> None:
        if mid > 0 and topic:
            await self.client(
                functions.messages.ReadDiscussionRequest(peer, topic, mid)
            )
        elif mid > 0:
            await self.client.send_read_acknowledge(peer, max_id=mid)

    async def typing(self, peer: Peer, topic: int | None = None) -> None:
        await self.client(
            functions.messages.SetTypingRequest(
                peer, types.SendMessageTypingAction(), top_msg_id=topic
            )
        )

    async def edit(self, peer: Peer, mid: int, text: str) -> Message:
        m = await self._get(peer, mid)
        return _message(
            await self.client.edit_message(m.chat_id, mid, text, parse_mode=None)
        )

    async def delete(self, peer: Peer, mid: int) -> None:
        m = await self._get(peer, mid)
        await self.client.delete_messages(m.chat_id, [mid], revoke=True)

    async def forward(
        self, peer: Peer, mid: int, target: Peer, topic: int | None = None
    ) -> None:
        m = await self._get(peer, mid)
        if (
            m.noforwards
            or getattr(m.chat, "noforwards", False)
            or getattr(m.media, "ttl_seconds", None)
        ):
            raise PermissionError("Пересылка недоступна")
        await self.client.forward_messages(
            target, m, top_msg_id=topic if topic != 1 else None
        )

    async def _refresh(self, peer: Peer, mid: int) -> None:
        # Polls, pins and reactions do not necessarily produce MessageEdited.
        if not self._listener:
            return
        try:
            m = await self._get(peer, mid)
        except (OSError, errors.RPCError, ValueError):
            # The mutation already succeeded. Don't prompt the user to retry it.
            return
        await self._listener("edit", m.chat_id, _message(m))

    async def react(self, peer: Peer, mid: int, emoji: str) -> None:
        reaction = [types.ReactionEmoji(emoji)] if emoji else []
        await self.client(
            functions.messages.SendReactionRequest(peer, mid, reaction=reaction)
        )
        await self._refresh(peer, mid)

    async def pin(self, peer: Peer, mid: int) -> None:
        await self.client.pin_message(peer, mid, notify=False)
        await self._refresh(peer, mid)

    async def pinned(self, peer: Peer) -> list[Message]:
        return [
            _message(m)
            async for m in self.client.iter_messages(
                peer, limit=40, filter=types.InputMessagesFilterPinned()
            )
        ]

    async def vote(self, peer: Peer, mid: int, index: int) -> None:
        m = await self._get(peer, mid)
        if (
            not m.poll
            or m.poll.poll.closed
            or not 0 <= index < len(m.poll.poll.answers)
        ):
            raise ValueError("Вариант недоступен")
        option = m.poll.poll.answers[index].option
        await self.client(functions.messages.SendVoteRequest(m.chat_id, mid, [option]))
        await self._refresh(m.chat_id, mid)

    async def profile(self, peer: Peer, mid: int) -> str:
        m = await self._get(peer, mid)
        return await self.info(m.sender_id or m.chat_id)

    async def info(self, peer: Peer) -> str:
        entity = await self.client.get_entity(peer)
        lines = [_title(entity), f"ID {self._remember(entity)}"]
        if username := getattr(entity, "username", None):
            lines.append(f"@{username}")
        if isinstance(entity, types.User):
            status = entity.status
            if isinstance(status, types.UserStatusOnline):
                lines.append("В сети")
            elif isinstance(status, types.UserStatusOffline):
                lines.append(
                    status.was_online.astimezone().strftime("Был(а) %d.%m.%Y %H:%M")
                )
            elif isinstance(status, types.UserStatusRecently):
                lines.append("Был(а) недавно")
            elif isinstance(status, types.UserStatusLastWeek):
                lines.append("Был(а) на этой неделе")
            elif isinstance(status, types.UserStatusLastMonth):
                lines.append("Был(а) в этом месяце")
            if entity.bot:
                lines.append("Бот")
            full = (
                await self.client(functions.users.GetFullUserRequest(entity))
            ).full_user
        elif isinstance(entity, types.Channel):
            lines.append("Канал" if entity.broadcast else "Супергруппа")
            full = (
                await self.client(functions.channels.GetFullChannelRequest(entity))
            ).full_chat
        elif isinstance(entity, types.Chat):
            lines.append(f"Группа · участников: {entity.participants_count}")
            full = (
                await self.client(functions.messages.GetFullChatRequest(entity.id))
            ).full_chat
        else:
            return clean("\n".join(lines))
        count = getattr(full, "participants_count", None)
        if count is not None:
            lines.append(f"Участников: {count}")
        if full.about:
            lines.append(full.about)
        return clean("\n".join(lines))

    async def members(self, peer: Peer) -> list[str]:
        return [
            _title(user) + (" @" + clean(user.username) if user.username else "")
            async for user in self.client.iter_participants(peer, limit=200)
        ]

    async def send_file(
        self,
        peer: Peer,
        path: Path | str,
        progress: Progress | None = None,
        topic: int | None = None,
    ) -> Message:
        path = Path(path).expanduser().resolve(strict=True)
        if not path.is_file():
            raise ValueError("Укажите обычный файл")
        # Telethon invokes hachoir for media metadata. It bypasses Python
        # logging and can print filenames and parser input directly to stderr.
        hachoir_log.use_print = False
        result = _message(
            await self.client.send_file(
                peer,
                str(path),
                progress_callback=progress,
                supports_streaming=path.suffix.lower() == ".mp4",
                reply_to=topic if topic != 1 else None,
            )
        )
        result.topic = result.topic or topic
        return result

    async def thumbnail(self, peer: Peer, mid: int, quality: int) -> bytes:
        if type(quality) is not int or not 1 <= quality <= 1280:
            raise ValueError("Неверный размер изображения")
        m = await self._get(peer, mid)
        if (
            m.noforwards
            or getattr(m.chat, "noforwards", False)
            or getattr(m.media, "ttl_seconds", None)
        ):
            raise PermissionError("Предпросмотр запрещён")
        if not _image(m):
            raise ValueError("Нет изображения")
        selected = _thumb(m, quality)
        with _Thumbnail() as output:
            await self.client.download_media(m, file=output, thumb=selected)
            if not output.tell():
                raise ValueError("Превью недоступно")
            return output.getvalue()

    async def download(
        self,
        peer: Peer,
        mid: int,
        directory: Path | str,
        progress: Progress | None = None,
    ) -> Path:
        from .media import destination

        m = await self._get(peer, mid)
        if (
            not m.file
            or m.noforwards
            or getattr(m.chat, "noforwards", False)
            or getattr(m.media, "ttl_seconds", None)
        ):
            raise ValueError("Загрузка недоступна")
        name = m.file.name or f"telegram-{mid}{m.file.ext or '.bin'}"
        with destination(Path(directory), name) as (path, stream):
            if (
                await self.client.download_media(
                    m, file=stream, progress_callback=progress
                )
                is None
            ):
                raise OSError("Файл недоступен")
        return path

    def listen(self, callback: Listener) -> None:
        self._listener = callback

        async def incoming(event: Any) -> None:
            await callback("new", event.chat_id, _message(event.message))

        async def edited(event: Any) -> None:
            await callback("edit", event.chat_id, _message(event.message))

        async def deleted(event: Any) -> None:
            await callback("delete", event.chat_id or 0, None)

        async def status(event: Any) -> None:
            if event.typing and event.chat_id:
                await callback("typing", event.chat_id, None)

        for handler, builder in (
            (incoming, events.NewMessage),
            (edited, events.MessageEdited),
            (deleted, events.MessageDeleted),
            (status, events.UserUpdate),
        ):
            self.client.add_event_handler(handler, builder())

    async def _sponsored(self, peer: int) -> Message | None:
        # Telegram requires a five-minute cache for both populated and empty responses.
        now = monotonic()
        if peer not in self._ads or self._ads[peer][0] <= now:
            result = await self.client(
                functions.messages.GetSponsoredMessagesRequest(peer)
            )
            ads = getattr(result, "messages", [])
            self._ads[peer] = (now + 300, ads[0] if ads else None)
            self._ads.move_to_end(peer)
            if len(self._ads) > 128:
                self._ads.popitem(last=False)
        ad = self._ads[peer][1]
        if not ad:
            return None
        prefix = "Рекомендуем" if ad.recommended else "Реклама"
        body = "\n".join(
            filter(
                None,
                [
                    ad.message,
                    ad.sponsor_info,
                    ad.additional_info,
                    ad.button_text,
                    ad.url,
                ],
            )
        )
        return Message(
            0,
            peer,
            clean(f"{prefix} · {ad.title}"),
            clean(body),
            datetime.now(UTC),
        )

    async def view_ad(self, peer: int) -> None:
        if peer in self._ads and (ad := self._ads[peer][1]):
            await self.client(
                functions.messages.ViewSponsoredMessageRequest(random_id=ad.random_id)
            )

    async def click_ad(self, peer: int) -> None:
        if peer in self._ads and (ad := self._ads[peer][1]):
            await self.client(
                functions.messages.ClickSponsoredMessageRequest(random_id=ad.random_id)
            )

    async def report_ad(self, peer: int, option: bytes = b"") -> dict[bytes, str]:
        ad = self._ads[peer][1]
        if not ad or not ad.can_report:
            raise ValueError("Жалобы недоступны")
        result = await self.client(
            functions.messages.ReportSponsoredMessageRequest(
                random_id=ad.random_id, option=option
            )
        )
        if hasattr(result, "options"):
            return {choice.option: clean(choice.text) for choice in result.options}
        del self._ads[peer]
        return {}
