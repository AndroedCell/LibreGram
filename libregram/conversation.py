import asyncio
import time

from textual.widgets import TextArea

from .models import Chat, Message
from .timeline import chat_row, render

PAGE = 40
CACHE = 120


class Conversation:
    def reset_data(self) -> None:
        self.topic = None
        self.topic_title = ""
        self.dismiss_mentions()
        self.viewport.clear_tiles()
        self.chat = None
        self.chats = []
        self.messages = []
        self.offset = 0
        self.folder = None
        self.filter = ""
        self.search = ""
        self.mode = None
        self.last_typing = 0
        if self.typing_timer:
            self.typing_timer.stop()
            self.typing_timer = None
        self.left.clear_options()
        self.history.clear_options()
        self.editor.clear()
        self.editor.disabled = True
        self.history.viewed = None
        self.left.border_title = "Диалоги"
        self.history.border_title = "История"
        self.update_title()
        self.panel(self.left)

    def update_title(self) -> None:
        from .security import clean

        self.heading.update(
            "LibreGram  /  "
            + clean(
                (self.chat.title if self.chat else self.cfg.account)
                + ("  /  " + self.topic_title if self.topic_title else "")
            ).replace("\n", " ")
        )
        self.update_composer()

    async def list_chats(self, offset: int = 0) -> None:
        batch = await self.api.dialogs(
            limit=PAGE, offset=offset, folder=self.folder, query=self.filter
        )
        if not batch and offset:
            self.status("Больше диалогов нет")
            return
        self.offset = offset
        self.chats = batch
        self.left.set_options(chat_row(c) for c in self.chats)
        self.left.highlighted = 0 if batch else None
        self.left.border_title = f"Диалоги · {1 + offset // PAGE}"
        self.panel(self.left)
        self.status("Ctrl+P · ещё" if len(batch) == PAGE else "Ctrl+N · открыть чат")

    def draw(self, selected: int | None = None, keep_scroll: bool = False) -> None:
        previous = self.history.scroll_y
        chat = self.chat
        self.history.set_options(
            render(
                self.messages,
                self.current_theme.primary,
                dark=self.current_theme.dark,
                group=bool(
                    chat
                    and chat.kind in ("group", "supergroup", "forum")
                    and self.theme != "monochrome"
                ),
                autoload=self.cfg.autoload,
                read=chat.read_outbox if chat else 0,
            )
        )
        self.viewport.schedule()
        if self.messages:
            index = next(
                (i for i, m in enumerate(self.messages) if m.id == selected),
                len(self.messages) - 1,
            )
            self.history.highlighted = index
            if keep_scroll:
                self.call_after_refresh(
                    lambda: self.history.scroll_to(
                        y=previous, animate=False, immediate=True
                    )
                )
            else:
                self.call_after_refresh(self.history.scroll_to_highlight)
        self.history.border_title = "Поиск" if self.search else "История"

    async def open_chat(
        self,
        chat: Chat,
        query: str = "",
        before: int = 0,
        *,
        topic: int | None = None,
        title: str = "",
        required: int | None = None,
    ) -> None:
        batch = await self.api.history(
            chat.id,
            limit=PAGE,
            before=before,
            query=query,
            **({"topic": topic} if topic else {}),
        )
        if required and not any(m.id == required for m in batch):
            self.status("Исходное сообщение недоступно")
            return
        if not self.chat or self.chat.id != chat.id or self.topic != topic:
            self.dismiss_mentions()
            self.viewport.clear_tiles()
            self.editor.clear()
            self.mode = None
        self.topic, self.topic_title = topic, title
        self.chat = chat
        self.editor.disabled = False
        self.search = query
        self.messages = list(reversed(batch))
        self.update_title()
        self.draw()
        self.panel(self.history if query or before else self.editor)
        self.status(chat.blocked or ("Нет сообщений" if not batch else ""))

        async def details():
            await self.api.enrich(chat)
            if self.chat is chat:
                self.update_composer()
                if chat.blocked:
                    self.status(chat.blocked)
                if chat.read_outbox:
                    self.draw(
                        self.selected().id if self.selected() else None,
                        keep_scroll=True,
                    )

        self.run_worker(details(), exit_on_error=False, group="rights", exclusive=True)
        if not query and not before:
            await self.read_latest()

    async def read_latest(self) -> None:
        latest = next((m.id for m in reversed(self.messages) if m.id), None)
        if latest:
            origin = self.chat
            await self.api.mark_read(origin.id, latest, **self.thread_args)
            if self.topic:
                return
            for index, chat in enumerate(self.chats):
                if chat.id == origin.id:
                    chat.unread = 0
                    self.left.replace_option_prompt_at_index(index, chat_row(chat))
                    break

    async def more(self) -> None:
        if self.focused is self.left or not self.chat:
            await self.list_chats(self.offset + PAGE)
            return
        first = next((m.id for m in self.messages if m.id), None)
        if first:
            older = await self.api.history(
                self.chat.id,
                limit=PAGE,
                before=first,
                query=self.search,
                **self.thread_args,
            )
            if older:
                self.messages = ([m for m in reversed(older) if m.id] + self.messages)[
                    :CACHE
                ]
                self.draw(first)
                return
        self.status("Больше сообщений нет")

    def selected(self) -> Message | None:
        i = self.history.highlighted
        return self.messages[i] if i is not None and i < len(self.messages) else None

    def merge(self, message: Message, follow: bool = False) -> None:
        current = self.selected()
        old = next((i for i, m in enumerate(self.messages) if m.id == message.id), None)
        if old is not None:
            self.messages[old] = message
        elif not self.search:
            self.messages.append(message)
            self.messages = self.messages[-CACHE:]
        self.draw(None if follow or not current else current.id)

    def preview_sent(self, msg: Message) -> None:
        for i, c in enumerate(self.chats):
            if c.id == msg.chat_id:
                c.preview = "Вы: " + (msg.text or msg.media)[:100]
                self.left.replace_option_prompt_at_index(i, chat_row(c))
                break

    async def submit_text(self) -> None:
        body = self.editor.text
        if not self.chat or not body.strip():
            return
        if len(body) > 4096:
            self.status("Не более 4096 символов в сообщении")
            return
        action, mid = self.mode or ("send", None)
        if action == "edit":
            msg = await self.api.edit(self.chat.id, mid, body)
        else:
            if not self.may_send():
                return
            self.status("Отправка…")
            source = next((m for m in self.messages if m.id == mid), None)
            thread = self.topic or (source.topic if source else None)
            msg = await self.api.send(
                self.chat.id,
                body,
                reply_to=mid,
                **({"topic": thread} if thread else {}),
            )
            self.sent()
            if source and not msg.reply_text:
                msg.reply_text = source.text or source.media
        if action == "send":
            self.preview_sent(msg)
        if self.editor.text == body:
            self.editor.clear()
        self.mode = None
        self.update_title()
        if self.search:
            await self.open_chat(self.chat, topic=self.topic, title=self.topic_title)
        else:
            self.merge(msg, True)
        self.status("Отправлено" if action != "edit" else "Изменено")

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        self.complete()
        if (
            self.api
            and self.chat
            and self.editor.text
            and time.monotonic() - self.last_typing > 5
        ):
            self.last_typing = time.monotonic()
            self.run_worker(
                self.api.typing(self.chat.id, **self.thread_args),
                exit_on_error=False,
                group="typing",
                exclusive=True,
            )

    async def receive(self, kind: str, chat_id: int, message: Message | None) -> None:
        if not self.api:
            return
        active = self.chat and self.chat.id == chat_id
        visible = (
            active
            and (not self.topic or not message or (message.topic or 1) == self.topic)
            and self.right.display
            and len(self.screen_stack) == 1
            and not self.search
        )
        if kind == "typing":
            if active:
                self.status("Печатает…")
                if self.typing_timer:
                    self.typing_timer.stop()
                self.typing_timer = self.set_timer(5, lambda: self.status(""))
        elif kind == "delete":
            if self.chat and (active or not chat_id):
                if message:
                    self.messages = [m for m in self.messages if m.id != message.id]
                    self.draw()
                elif not self.search:
                    origin = self.chat
                    batch = await self.api.history(
                        origin.id, limit=PAGE, **self.thread_args
                    )
                    if self.chat is origin and not self.search:
                        self.messages = list(reversed(batch))
                        self.draw()
        elif message:
            if kind == "new":
                for i, c in enumerate(self.chats):
                    if c.id == chat_id:
                        c.preview = ("Вы: " if message.out else "") + (
                            message.text or message.media
                        )[:100]
                        if (
                            not visible
                            or self.history.highlighted != len(self.messages) - 1
                        ) and not message.out:
                            c.unread += 1
                        self.left.replace_option_prompt_at_index(i, chat_row(c))
                        break
                else:
                    if (
                        not self.filter
                        and self.folder is None
                        and not self.offset
                        and not active
                    ):
                        self.run_worker(
                            self.refresh_dialogs(),
                            group="refresh",
                            exclusive=True,
                            exit_on_error=False,
                        )
                    else:
                        self.status("Новый диалог · Ctrl+G для обновления")
            if (
                active
                and (not self.topic or self.topic == (message.topic or 1))
                and (kind == "new" or any(m.id == message.id for m in self.messages))
            ):
                follow = self.history.highlighted in (None, len(self.messages) - 1)
                if (
                    message.reply_to
                    and not message.reply_text
                    and not any(m.id == message.reply_to for m in self.messages)
                ):
                    self.run_worker(self.load_reply(message), exit_on_error=False)
                self.merge(message, follow)
                if kind == "new" and visible and follow and not message.out:
                    await self.read_latest()

    async def load_reply(self, message: Message) -> None:
        await self.api.fill_replies([message])
        if message.reply_text and any(m is message for m in self.messages):
            self.draw(self.selected().id if self.selected() else None, keep_scroll=True)

    async def refresh_dialogs(self) -> None:
        api = self.api
        current = self.chats
        await asyncio.sleep(0.35)
        if self.api is not api or self.chats is not current:
            return
        batch = await api.dialogs(limit=PAGE)
        if self.api is not api or self.chats is not current:
            return
        index = self.left.highlighted
        selected = current[index].id if index is not None else None
        self.chats = batch
        self.left.set_options(chat_row(c) for c in batch)
        self.left.highlighted = next(
            (i for i, c in enumerate(batch) if c.id == selected), 0 if batch else None
        )

    async def connection_watch(self) -> None:
        previous = None
        while True:
            await asyncio.sleep(5)
            if self.api:
                online = self.session.client.is_connected()
                if online != previous:
                    self.status("" if online else "Переподключение…")
                    previous = online
                if not online and self.session.client.disconnected.done():
                    try:
                        await self.session.client.connect()
                    except (OSError, ConnectionError):
                        continue
