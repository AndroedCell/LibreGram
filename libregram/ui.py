import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

from rich.text import Text
from telethon import errors
from textual import events
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import OptionList, Static, TextArea

from . import themes
from .actions import Actions
from .composer import Composer
from .config import Config
from .conversation import PAGE, Conversation
from .dialogs import Dialog
from .errors import describe
from .i18n import HELP, SHORTCUTS
from .inline import Pictures, Viewport
from .login import Login
from .security import clean
from .viewer import detect_mode


class History(OptionList):
    """Report impressions only when all rows of the ad fit in the viewport."""

    viewed = None

    async def _on_click(self, event: events.Click) -> None:
        if event.style.meta.get("jump"):
            event.prevent_default()
            event.stop()
            index = event.style.meta.get("option")
            if index is not None and index < len(self.app.messages):
                msg = self.app.messages[index]
                self.app.launch(lambda: self.app.jump(msg))

    def render_lines(self, crop):
        lines = super().render_lines(crop)
        messages = getattr(self.app, "messages", ())
        if messages and len(messages) == self.option_count and self.app.api:
            first = int(self.scroll_y)
            bottom = first + self.scrollable_content_region.height
            for i, msg in enumerate(messages):
                if msg.id or self.viewed is msg:
                    continue
                start = self._index_to_line.get(i)
                if (
                    start is not None
                    and first <= start
                    and start + self._heights[i] <= bottom
                ):
                    self.viewed = msg
                    self.run_worker(
                        self.app.api.view_ad(msg.chat_id), exit_on_error=False
                    )
        self.app.viewport.schedule()
        return lines


class LibreGram(Pictures, Composer, Login, Conversation, Actions, App):
    ENABLE_COMMAND_PALETTE = False
    CSS_PATH = "style.tcss"
    TITLE = "LibreGram"

    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.detected_mode = detect_mode()
        self.image_mode = (
            self.detected_mode if cfg.image_mode == "auto" else cfg.image_mode
        )
        self.api = self.session = self.typing_timer = None
        self.chat = self.mode = None
        self.running_command = False
        self.palettes = themes.install(self, cfg)
        self._bindings.key_to_bindings.pop("ctrl+q", None)
        self.shortcuts = {
            action: cfg.keys.get(action, key) for action, (key, _) in SHORTCUTS.items()
        }
        for action, key in self.shortcuts.items():
            self._bindings.bind(key, f"shortcut('{action}')", priority=True)
        for key in ("up", "down"):
            self._bindings.bind(key, f"shortcut('mention_{key}')", priority=True)
        if self.shortcuts["reply"] == "r":
            self._bindings.bind("R", "shortcut('reply')", priority=True)
        for letter in "hjkl":
            self._bindings.bind(letter, f"shortcut('{letter}')", priority=True)

    def compose(self) -> ComposeResult:
        self.heading = Static("LibreGram", id="title", markup=False)
        self.left = OptionList(id="left")
        self.history = History(id="history")
        self.editor = TextArea(
            id="editor", placeholder="Введите сообщение…", highlight_cursor_line=False
        )
        self.editor.cursor_blink = False
        self.editor.disabled = True
        self.state_line = Static(id="state", markup=False)
        self.viewport = Viewport(self.history)
        self.suggest = Static(id="suggest", markup=False)
        self.right = Vertical(self.viewport, self.suggest, self.editor, id="right")
        yield self.heading
        yield Horizontal(self.left, self.right)
        yield self.state_line
        yield Static(
            "   ".join(
                self.shortcuts[k].upper().replace("CTRL+", "^") + " " + SHORTCUTS[k][1]
                for k in (
                    "help",
                    "accounts",
                    "menu",
                    "search",
                    "folders",
                    "settings",
                    "quit",
                )
            ),
            id="tips",
            markup=False,
        )

    def on_mount(self) -> None:
        self.reset_data()
        self.launch(self.start_account)
        self.run_worker(self.connection_watch(), exit_on_error=False)

    def on_resize(self, event: events.Resize) -> None:
        if hasattr(self, "left"):
            self.screen_stack[0].set_class(event.size.height < 17, "short")
            self.layout_panels(
                self.focused is self.left or not self.chat, event.size.width
            )

    def layout_panels(self, dialogs: bool, width: int = 0) -> None:
        narrow = (width or self.size.width) < 70
        self.screen_stack[0].set_class(narrow, "narrow")
        self.left.display = dialogs or not narrow
        self.right.display = not dialogs or not narrow
        self.viewport.schedule()

    def panel(self, widget) -> None:
        self.layout_panels(widget is self.left)
        widget.focus()

    def status(self, text: str) -> None:
        connected = self.api and self.session.client.is_connected()
        label = "В сети" if connected else "Нет связи"
        self.state_line.update(clean(f"{label} · {self.cfg.account}   {text}"))

    async def ask(self, title: str, value: str = "", **kwargs) -> str | None:
        return await self.push_screen_wait(Dialog(title, value=value, **kwargs))

    async def choose(self, title: str, options: list[str]) -> int | None:
        return await self.push_screen_wait(Dialog(title, options))

    async def show(self, title: str, body: str | Text) -> None:
        await self.push_screen_wait(Dialog(title, body=body))

    async def confirm(self, title: str) -> bool:
        return await self.choose(title, ["Отмена", "Да"]) == 1

    async def help_window(self) -> None:
        table = "\n".join(
            f"{key:<15} {SHORTCUTS[name][1]}" for name, key in self.shortcuts.items()
        )
        await self.show("Справка", table + "\n" + HELP)

    async def settings(self) -> None:
        choice = await self.choose(
            "Настройки",
            [
                "Тема · " + self.theme,
                "Vim · " + ("вкл" if self.cfg.vim else "выкл"),
                "Загрузки · " + str(self.cfg.downloads),
                "Аккаунты",
                "Путь к конфигурации",
                "Изображения и кэш",
            ],
        )
        if choice == 0:
            i = await self.choose("Тема", self.palettes)
            if i is not None:
                self.change_theme(self.palettes[i])
        elif choice == 1:
            self.cfg.vim = not self.cfg.vim
            self.cfg.save()
        elif choice == 2:
            if path := await self.ask("Папка загрузок", str(self.cfg.downloads)):
                self.cfg.downloads = Path(path).expanduser()
                self.cfg.save()
        elif choice == 3:
            await self.accounts()
        elif choice == 4:
            await self.show("Конфигурация", str(self.cfg.path))
        elif choice == 5:
            await self.picture_settings()

    def change_theme(self, name: str) -> None:
        self.theme = self.cfg.theme = name
        self.cfg.save()
        self.draw(self.selected().id if self.selected() else None)
        self.status(name)

    def launch(self, command: Callable[[], Awaitable]) -> None:
        if self.running_command:
            return
        self.running_command = True

        async def guarded():
            try:
                await command()
            except Exception as exc:  # noqa: BLE001 - sanitize all failures at the UI boundary.
                if isinstance(exc, errors.SlowModeWaitError) and self.chat:
                    self.sent(exc.seconds)
                self.status(describe(exc))
                self.notify(describe(exc), severity="error", markup=False)
            finally:
                self.running_command = False

        self.run_worker(guarded())

    def check_action(self, action, parameters):
        if action == "shortcut":
            name = parameters[0]
            if name == "quit":
                return True
            if len(self.screen_stack) > 1:
                return False
            if name in ("view", "reply", "jump"):
                return self.focused is self.history
            if name.startswith("mention_"):
                return bool(self.focused is self.editor and self.candidates)
            if name in ("h", "j", "k", "l"):
                return self.cfg.vim and isinstance(self.focused, OptionList)
        return True

    def action_shortcut(self, name: str) -> None:
        if name == "quit":
            self.exit()
        elif (
            self.candidates
            and self.focused is self.editor
            and name in ("next", "back", "mention_up", "mention_down")
        ):
            if name == "next":
                self.accept_mention()
            elif name == "back":
                self.dismiss_mentions()
            else:
                self.candidate = (
                    self.candidate + (1 if name == "mention_down" else -1)
                ) % len(self.candidates)
                self.show_candidates()
        elif name in ("reply", "view", "jump"):
            msg = self.selected()
            if msg and msg.id:
                self.launch(lambda: self.message_action(name, msg, []))
        elif name in ("j", "k"):
            if name == "j":
                self.focused.action_cursor_down()
            else:
                self.focused.action_cursor_up()
        elif name in ("next", "l", "h"):
            if self.chat:
                panels = [self.left, self.history, self.editor]
                idx = panels.index(self.focused) if self.focused in panels else 0
                self.panel(panels[(idx + (-1 if name == "h" else 1)) % 3])
        elif name == "newline":
            if self.focused is self.editor:
                self.editor.insert("\n")
        elif name == "back":
            if self.mode:
                if self.mode[0] == "edit":
                    self.editor.clear()
                self.mode = None
                self.update_title()
            elif self.focused is not self.left:
                self.panel(self.left)
            elif self.api:
                if not self.offset:
                    self.filter = ""
                    self.folder = None
                self.launch(lambda: self.list_chats(max(0, self.offset - PAGE)))
        elif name == "theme":
            self.change_theme(
                self.palettes[
                    (self.palettes.index(self.theme) + 1) % len(self.palettes)
                ]
            )
        elif name == "submit":
            if isinstance(self.focused, OptionList):
                self.focused.action_select()
            elif self.api:
                self.launch(self.submit_text)
        elif name in ("help", "settings", "accounts"):
            self.launch(
                {
                    "help": self.help_window,
                    "settings": self.settings,
                    "accounts": self.accounts,
                }[name]
            )
        elif self.api:
            self.launch(
                {
                    "new": self.new_chat,
                    "topics": self.choose_topic,
                    "folders": self.folders,
                    "search": self.find_text,
                    "file": self.send_path,
                    "more": self.more,
                    "menu": self.menu,
                }[name]
            )
        else:
            self.launch(self.start_account)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list is self.left and event.option_index < len(self.chats):
            chat = self.chats[event.option_index]
            self.launch(lambda: self.open_chat(chat))
        elif event.option_list is self.history:
            self.launch(self.menu)

    def on_click(self, event: events.Click) -> None:
        if event.widget and event.widget.id == "tips":
            self.launch(self.help_window)
        elif event.widget is self.heading:
            self.launch(self.accounts)


def run(config: Config) -> None:
    async def start():
        app = LibreGram(config)
        try:
            await app.run_async()
        finally:
            await app.close_session()

    asyncio.run(start())
