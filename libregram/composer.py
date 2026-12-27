"""Editor state, participant completion and topic-aware sending."""

import asyncio
import math
import re
import time

from rich.text import Text

from .security import clean


class Composer:
    topic: int | None = None
    topic_title = ""
    cooldown = None
    candidates: tuple[str, ...] = ()
    candidate = 0
    token = None

    @property
    def thread_args(self) -> dict:
        return {"topic": self.topic} if self.topic else {}

    async def choose_topic(self) -> None:
        if not self.chat or self.chat.kind != "forum":
            self.status("Этот чат без тем")
            return
        topics = await self.api.topics(self.chat.id)
        choices = {None: "Все темы", **topics}
        i = await self.choose("Темы", list(choices.values()))
        if i is not None:
            key = list(choices)[i]
            await self.open_chat(
                self.chat, topic=key, title=choices[key] if key else ""
            )

    def update_composer(self) -> None:
        if self.cooldown:
            self.cooldown.stop()
            self.cooldown = None
        chat = self.chat
        wait = math.ceil(chat.next_send - time.time()) if chat else 0
        self.editor.read_only = bool(chat and chat.blocked)
        title = "Сообщение"
        if chat and chat.blocked:
            title = chat.blocked
        elif self.mode:
            action, mid = self.mode
            msg = next((m for m in self.messages if m.id == mid), None)
            title = (
                "Правка"
                if action == "edit"
                else "Ответ · "
                + (msg.text or msg.media or msg.sender if msg else "сообщение")
            )
        if wait > 0:
            title += f" · отправка через {wait} с"
            self.cooldown = self.set_timer(1, self.update_composer)
        elif chat and chat.slow:
            title += f" · интервал {chat.slow} с"
        self.editor.border_title = Text(clean(title).replace("\n", " ")[:100])

    def may_send(self, plain: bool = True) -> bool:
        if not self.chat:
            return False
        if plain and self.chat.blocked:
            self.status(self.chat.blocked)
            return False
        if self.chat.next_send > time.time():
            self.status("Медленный режим · дождитесь окончания отсчёта")
            return False
        return True

    def sent(self, seconds: int | None = None) -> None:
        interval = self.chat.slow if seconds is None else seconds
        if interval:
            self.chat.next_send = math.ceil(time.time() + interval)
            self.update_composer()

    def mention_token(self):
        if not self.chat or self.chat.kind not in ("group", "supergroup", "forum"):
            return None
        row, col = self.editor.cursor_location
        text = self.editor.document.get_line(row)[:col]
        match = re.search(r"(?<!\w)@([a-zA-Z0-9_]{0,32})$", text)
        return (row, match.start(), col, match[1]) if match else None

    def dismiss_mentions(self) -> None:
        self.candidates = ()
        self.token = None
        self.suggest.remove_class("active")

    def complete(self) -> None:
        token = self.mention_token()
        self.dismiss_mentions()
        if not token or not self.api:
            return
        self.token = token
        origin = self.chat

        async def lookup():
            await asyncio.sleep(0.22)
            if self.token != token or self.chat is not origin:
                return
            names = await self.api.mentions(origin.id, token[-1])
            if (
                self.token == token
                and self.chat is origin
                and self.mention_token() == token
                and self.editor.has_focus
            ):
                self.candidates = tuple(
                    n for n in names if re.fullmatch("[a-zA-Z0-9_]{1,32}", n)
                )[:10]
                if self.candidates:
                    self.candidate = 0
                    self.show_candidates()

        self.run_worker(lookup(), group="mentions", exclusive=True, exit_on_error=False)

    def show_candidates(self) -> None:
        start = max(0, self.candidate - 1)
        self.suggest.update(
            "\n".join(
                ("› " if i == self.candidate else "  ")
                + "@"
                + name
                + ("   Tab" if i == self.candidate else "")
                for i, name in enumerate(self.candidates)
                if start <= i < start + (2 if self.size.height < 17 else 4)
            )
        )
        self.suggest.add_class("active")

    def accept_mention(self) -> None:
        if self.token == self.mention_token() and self.candidates:
            row, start, end, _ = self.token
            name = "@" + self.candidates[self.candidate] + " "
            self.editor.replace(name, (row, start), (row, end))
            self.editor.move_cursor((row, start + len(name)))
        self.dismiss_mentions()

    async def jump(self, msg) -> None:
        if not msg or not msg.reply_to:
            return
        for i, other in enumerate(self.messages):
            if other.id == msg.reply_to:
                self.panel(self.history)
                self.history.highlighted = i
                self.history.scroll_to_highlight()
                return
        await self.open_chat(
            self.chat,
            before=msg.reply_to + 1,
            topic=self.topic,
            title=self.topic_title,
            required=msg.reply_to,
        )

    async def receipt(self, event) -> None:
        if not event.outbox or not event.max_id or event.contents:
            return
        for chat in self.chats:
            if chat.id == event.chat_id:
                chat.read_outbox = max(chat.read_outbox, event.max_id)
        if self.chat and self.chat.id == event.chat_id:
            self.chat.read_outbox = max(self.chat.read_outbox, event.max_id)
            self.draw(self.selected().id if self.selected() else None, keep_scroll=True)
