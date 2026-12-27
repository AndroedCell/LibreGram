import asyncio
import re
import webbrowser
from pathlib import Path

from . import media
from .models import Message
from .security import clean


def peer(value: str) -> int | str:
    return int(value) if value.lstrip("-").isdigit() else value


class Actions:
    async def new_chat(self) -> None:
        name = await self.ask("@username, ID или me для Избранного")
        if name:
            await self.open_chat(await self.api.resolve(peer(name.strip())))

    async def folders(self) -> None:
        folders = {None: "Все диалоги", **await self.api.folders()}
        index = await self.choose("Папки", list(folders.values()))
        if index is not None:
            self.folder = list(folders)[index]
            self.filter = ""
            await self.list_chats()

    async def find_text(self) -> None:
        actions = ["Диалоги", "Во всех сообщениях"]
        if self.chat:
            actions.append("В текущем чате")
        choice = await self.choose("Поиск", actions)
        if choice is None:
            return
        query = await self.ask("Текст поиска")
        if query is None:
            return
        if choice == 0:
            self.filter = query
            await self.list_chats()
        elif choice == 1 and query:
            await self.results(await self.api.search(query))
        elif choice == 2:
            await self.open_chat(
                self.chat, query, topic=self.topic, title=self.topic_title
            )

    async def results(self, messages: list[Message]) -> None:
        if not messages:
            self.status("Ничего не найдено")
            return
        index = await self.choose(
            "Сообщения", [f"{m.sender} · {m.text[:120] or m.media}" for m in messages]
        )
        if index is not None:
            msg = messages[index]
            await self.open_chat(await self.api.resolve(msg.chat_id), before=msg.id + 1)

    def progress(self, current: int, total: int | None) -> None:
        self.status(
            f"Передача · {current * 100 // total}%"
            if total
            else f"Передача · {current} Б"
        )

    async def send_path(self) -> None:
        if self.may_send(False) and (value := await self.ask("Путь к файлу")):
            path = Path(value).expanduser()
            if await self.confirm(f"Отправить {path.name} в {self.chat.title}?"):
                msg = await self.api.send_file(
                    self.chat.id, path, self.progress, **self.thread_args
                )
                self.preview_sent(msg)
                self.merge(msg, True)
                self.sent()
                self.status("Файл отправлен")

    async def attachment(self, msg: Message) -> None:
        path = await self.api.download(
            msg.chat_id, msg.id, self.cfg.downloads, self.progress
        )
        self.status(f"Сохранено · {path}")
        action = await self.choose(
            str(path),
            [
                "Оставить в загрузках",
                "Предпросмотр изображения",
                "Воспроизвести через mpv",
                "Открыть системным приложением",
            ],
        )
        if action == 1:
            await self.show(
                path.name,
                await asyncio.to_thread(
                    media.preview, path, max(8, min(70, self.size.width - 10))
                ),
            )
        elif action == 2:
            await media.play(path)
        elif action == 3 and await self.confirm("Открыть файл? Это может быть опасно."):
            await asyncio.to_thread(media.open_file, path)

    async def menu(self) -> None:
        if not self.chat:
            return await self.new_chat()
        cid = self.chat.id
        msg = self.selected()
        actions = {}
        links = []
        if msg:
            links = re.findall(r"""https?://[^\s<>"']+""", clean(msg.text))
            links = list(dict.fromkeys([*msg.links, *links]))
            if msg.id:
                actions.update(
                    reply="Ответить",
                    copy="Копировать текст",
                    forward="Переслать",
                    react="Реакция",
                    profile="Профиль автора",
                )
                if msg.reply_to:
                    actions["jump"] = "К исходному сообщению"
                if msg.image and not msg.protected:
                    actions["view"] = "Просмотреть изображение"
                if msg.poll:
                    actions["vote"] = "Проголосовать"
                if msg.media:
                    actions["download"] = "Скачать вложение"
                if msg.protected:
                    for restricted in ("download", "forward", "copy"):
                        actions.pop(restricted, None)
                if msg.out:
                    actions["edit"] = "Изменить"
                actions.update(pin="Закрепить", delete="Удалить")
            else:
                actions["report"] = "Пожаловаться на рекламу"
            if links:
                actions["link"] = "Открыть ссылку"
        if self.chat.kind == "forum":
            actions["topics"] = "Темы группы"
        actions.update(
            info="О чате",
            members="Участники",
            pinned="Закреплённые",
            latest="Последние сообщения",
            file="Отправить файл",
        )
        index = await self.choose(self.chat.title, list(actions.values()))
        if index is None:
            return
        op = list(actions)[index]
        if op == "topics":
            await self.choose_topic()
        elif op == "info":
            await self.show("О чате", await self.api.info(cid))
        elif op == "members":
            await self.show(
                "Участники",
                "\n".join(await self.api.members(cid)) or "Нет доступных участников",
            )
        elif op == "pinned":
            await self.results(await self.api.pinned(cid))
        elif op == "latest":
            await self.open_chat(self.chat, topic=self.topic, title=self.topic_title)
        elif op == "file":
            await self.send_path()
        elif msg:
            await self.message_action(op, msg, links)

    async def message_action(self, op: str, msg: Message, links: list[str]) -> None:
        cid, mid = msg.chat_id, msg.id
        if op == "jump":
            await self.jump(msg)
        elif op == "view":
            await self.view_image(msg)
        elif op in ("reply", "edit"):
            if op == "edit":
                if self.editor.text and not await self.confirm("Заменить черновик?"):
                    return
                self.editor.load_text(msg.text)
                self.editor.move_cursor(self.editor.document.end)
            self.mode = (op, mid)
            self.update_title()
            self.panel(self.editor)
        elif op == "copy":
            self.copy_to_clipboard(clean(msg.text))
            self.status("Текст передан терминалу · OSC 52")
        elif op == "forward":
            if name := await self.ask("Переслать в @username, ID или me"):
                await self.api.forward(cid, mid, peer(name))
                self.status("Переслано")
        elif op == "react":
            emoji = await self.ask("Эмодзи · пустая строка снимает реакцию")
            if emoji is not None:
                await self.api.react(cid, mid, emoji)
        elif op == "profile":
            await self.show("Профиль", await self.api.profile(cid, mid))
        elif op == "vote":
            index = await self.choose("Проголосовать", list(msg.poll))
            if index is not None:
                await self.api.vote(cid, mid, index)
        elif op == "pin":
            if await self.confirm("Закрепить сообщение?"):
                await self.api.pin(cid, mid)
        elif op == "delete":
            if await self.confirm("Удалить сообщение для всех?"):
                await self.api.delete(cid, mid)
                self.messages = [m for m in self.messages if m.id != mid]
                self.draw()
        elif op == "download":
            await self.attachment(msg)
        elif op == "link":
            choice = await self.choose("Открыть в браузере", links)
            if choice is not None:
                if not mid:
                    await self.api.click_ad(cid)
                if not await asyncio.to_thread(webbrowser.open, links[choice]):
                    self.status("Браузер недоступен")
        elif op == "report":
            options = await self.api.report_ad(cid)
            while options:
                choice = await self.choose("Причина", list(options.values()))
                if choice is None:
                    break
                options = await self.api.report_ad(cid, list(options)[choice])
            else:
                self.messages = [m for m in self.messages if m.id]
                self.draw()
