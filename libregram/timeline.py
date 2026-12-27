from zlib import crc32

from rich.style import Style
from rich.text import Text

from .models import Chat, Message
from .security import clean

SLOT = 8
DARK = (
    "#95c8ff",
    "#e4adff",
    "#74dfc0",
    "#ffc785",
    "#fa9cb4",
    "#b9d989",
    "#93deeb",
    "#d7baff",
)
LIGHT = (
    "#165195",
    "#843f91",
    "#006b55",
    "#974a00",
    "#b22a4c",
    "#496813",
    "#146677",
    "#6043a5",
)


def sender_color(msg: Message, dark: bool) -> str:
    key = str(msg.sender_id or msg.sender).encode()
    palette = DARK if dark else LIGHT
    return palette[crc32(key) % len(palette)]


def chat_row(chat: Chat) -> Text:
    row = Text(no_wrap=True, overflow="ellipsis")
    if chat.unread:
        row.append(f"{chat.unread} · ", "bold")
    row.append(
        clean(chat.title).replace("\n", " "), style="bold" if chat.unread else ""
    )
    if chat.preview:
        row.append("\n" + clean(chat.preview).replace("\n", " ")[:100], "dim")
    return row


def render(
    messages: list[Message],
    accent: str,
    *,
    dark: bool = True,
    group: bool = False,
    autoload: bool = True,
    read: int = 0,
) -> list[Text]:
    day = None
    rows = []
    lookup = {m.id: m for m in messages}
    for msg in messages:
        when = msg.date.astimezone()
        row = Text()
        if when.date() != day:
            day = when.date()
            row.append(when.strftime("── %d.%m.%Y ──\n"), "dim")
        elif rows:
            row.append("──────────────\n", "dim")
        row.append(when.strftime("%H:%M  "), "dim")
        color = accent if msg.out else sender_color(msg, dark) if group else ""
        row.append(
            "Вы" if msg.out else clean(msg.sender).replace("\n", " "), "bold " + color
        )
        if msg.out:
            row.append("  ✓✓" if msg.read or msg.id <= read else "  ✓", "dim")
        if msg.pinned:
            row.append("  закреплено", "dim")
        if msg.reply_to:
            original = lookup.get(msg.reply_to)
            snippet = (original.text or original.media) if original else msg.reply_text
            row.append(
                "\n↳ "
                + clean(snippet or "Открыть исходное сообщение").replace("\n", " ")[
                    :110
                ],
                Style(color=accent, italic=True, meta={"jump": True}),
            )
        if msg.text:
            row.append("\n" + clean(msg.text))
        if msg.media:
            row.append(
                "\n" + clean(msg.media) + (f" · {msg.size:,} Б" if msg.size else ""),
                "italic",
            )
        for n, answer in enumerate(msg.poll, 1):
            row.append(f"\n {n}. " + clean(answer))
        if msg.reactions:
            row.append("\n" + clean(msg.reactions), accent)
        if msg.image and not msg.protected and autoload:
            row.append("\n " * SLOT)
        rows.append(row)
    return rows
