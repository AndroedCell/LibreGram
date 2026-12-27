from dataclasses import dataclass
from datetime import datetime


@dataclass(slots=True)
class Chat:
    id: int
    title: str
    unread: int = 0
    preview: str = ""
    kind: str = "private"
    blocked: str = ""
    slow: int = 0
    next_send: int = 0
    read_outbox: int = 0


@dataclass(slots=True)
class Message:
    id: int
    chat_id: int
    sender: str
    text: str
    date: datetime
    out: bool = False
    media: str = ""
    size: int = 0
    poll: tuple[str, ...] = ()
    reply_to: int | None = None
    reactions: str = ""
    pinned: bool = False
    links: tuple[str, ...] = ()
    protected: bool = False
    sender_id: int | None = None
    reply_text: str = ""
    image: str = ""
    topic: int | None = None
    read: bool = False
    image_id: int = 0
