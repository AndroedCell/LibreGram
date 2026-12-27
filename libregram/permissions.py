"""Interpret Telegram's per-user and default restrictions on plain text."""

from datetime import datetime
from time import time
from typing import Any

from telethon import types

from .models import Chat


def chat_kind(entity: Any) -> str:
    if isinstance(entity, (types.Chat, types.ChatForbidden)):
        return "group"
    if getattr(entity, "forum", False):
        return "forum"
    if getattr(entity, "megagroup", False) or getattr(entity, "gigagroup", False):
        return "supergroup"
    # A Channel is not necessarily broadcast. Incomplete data must not
    # turn an otherwise writable megagroup into a read-only channel.
    if getattr(entity, "broadcast", False):
        return "broadcast"
    if isinstance(entity, types.Channel):
        return "supergroup"
    return "private"


def _unix(value: datetime | int | None) -> int:
    return int(value.timestamp()) if isinstance(value, datetime) else int(value or 0)


def _restriction(rights: types.ChatBannedRights | None, personal: bool) -> str:
    if not rights:
        return ""
    end = _unix(getattr(rights, "until_date", None))
    if end and end <= time():
        return ""
    if getattr(rights, "view_messages", False):
        return "Нет доступа к чату"
    if getattr(rights, "send_messages", False) or getattr(rights, "send_plain", False):
        if not personal:
            return "В этой группе запрещены текстовые сообщения"
        if end:
            return datetime.fromtimestamp(end).strftime(
                "Отправка запрещена до %d.%m.%Y %H:%M"
            )
        return "Администратор ограничил отправку сообщений"
    return ""


def _blocked(entity: Any, boosted: bool) -> str:
    if isinstance(entity, (types.ChatForbidden, types.ChannelForbidden)):
        return "Нет доступа к чату"
    if getattr(entity, "deleted", False):
        return "Аккаунт удалён"
    if getattr(entity, "deactivated", False) or getattr(entity, "migrated_to", None):
        return "Группа больше не активна"
    if getattr(entity, "creator", False) or getattr(entity, "min", False):
        return ""
    admin = getattr(entity, "admin_rights", None)
    if chat_kind(entity) == "broadcast":
        return (
            ""
            if getattr(admin, "post_messages", False)
            else "Нет права публикации в канале"
        )
    if admin:
        return ""
    if getattr(entity, "gigagroup", False):
        return "Писать могут только администраторы"
    if getattr(entity, "left", False) and (
        isinstance(entity, types.Chat) or getattr(entity, "join_to_send", False)
    ):
        return "Для отправки сообщений вступите в группу"
    reason = _restriction(getattr(entity, "banned_rights", None), True)
    if reason or boosted:
        return reason
    return _restriction(getattr(entity, "default_banned_rights", None), False)


def apply_permissions(chat: Chat, entity: Any, full: Any = None) -> None:
    chat.kind = chat_kind(entity)
    required = getattr(full, "boosts_unrestrict", None)
    boosted = bool(required and (getattr(full, "boosts_applied", 0) or 0) >= required)
    chat.blocked = _blocked(entity, boosted)
    chat.slow = 0
    chat.next_send = 0
    if not (
        boosted
        or getattr(entity, "creator", False)
        or getattr(entity, "admin_rights", None)
    ):
        chat.slow = getattr(full, "slowmode_seconds", None) or 0
        chat.next_send = _unix(getattr(full, "slowmode_next_send_date", None))
    chat.read_outbox = max(
        chat.read_outbox, getattr(full, "read_outbox_max_id", None) or 0
    )
