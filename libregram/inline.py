"""Fixed-size slots keep scroll offsets independent of network completion."""

import asyncio

from telethon import errors
from textual.containers import Container
from textual.widgets import Static

from . import media
from .images import ImageCache
from .models import Message
from .timeline import SLOT
from .viewer import Viewer, image_widget


class Tile(Container):
    def __init__(self, msg: Message, width: int):
        super().__init__(classes="picture")
        self.msg = msg
        self.styles.width = width
        self.styles.height = SLOT
        self.bound = width
        self.crop_top = 0

    def on_mount(self) -> None:
        self.run_worker(self.load(), exit_on_error=False)

    async def load(self) -> None:
        await asyncio.sleep(0.08)
        if not self.is_mounted:
            return
        try:
            image = await self.app.fetch_image(self.msg, self.app.cfg.quality)
            picture = image_widget(image, self.app.image_mode, self.bound, SLOT)
        except (OSError, ValueError, RuntimeError, errors.RPCError):
            picture = Static("Нет миниатюры · V для просмотра")
        if self.is_mounted:
            picture.styles.offset = (0, -self.crop_top)
            await self.mount(picture)

    def on_click(self, event) -> None:
        event.stop()
        self.app.launch(lambda: self.app.view_image(self.msg))

    def on_mouse_scroll_down(self, event) -> None:
        event.stop()
        self.app.history.scroll_down(animate=False)

    def on_mouse_scroll_up(self, event) -> None:
        event.stop()
        self.app.history.scroll_up(animate=False)


class Viewport(Container):
    def __init__(self, history):
        super().__init__(history, id="viewport")
        self.history = history
        self.tiles = {}
        self.pending = False

    def clear_tiles(self) -> None:
        for tile in self.tiles.values():
            tile.remove()
        self.tiles.clear()

    def schedule(self) -> None:
        if not self.pending and self.is_mounted:
            self.pending = True
            self.call_after_refresh(self.sync_tiles)

    def sync_tiles(self) -> None:
        self.pending = False
        h = self.history
        region = h.scrollable_content_region
        width = min(52, region.width - 2)
        visible = {}
        if (
            self.app.api
            and self.app.cfg.autoload
            and self.app.right.display
            and width > 2
            and region.height
        ):
            # OptionList already measured wrapped lines, borders and scrollbars.
            first = h.scroll_offset.y
            for i, _ in h._lines[first : first + region.height]:
                if i >= len(self.app.messages):
                    continue
                msg = self.app.messages[i]
                if not msg.image or msg.protected:
                    continue
                top = h._index_to_line[i] + h._heights[i] - SLOT - first
                if top < region.height and top + SLOT > 0:
                    visible[(msg.chat_id, msg.id, msg.image_id, width)] = (msg, top)
        for key in self.tiles.keys() - visible.keys():
            self.tiles.pop(key).remove()
        for key, (msg, y) in visible.items():
            tile = self.tiles.get(key)
            if tile is None:
                tile = Tile(msg, width)
                self.tiles[key] = tile
                self.mount(tile)
            # Clip at the inside edges of the list, including partially visible rows.
            tile.styles.offset = (2, max(0, y) + 1)
            tile.styles.height = min(region.height, y + SLOT) - max(0, y)
            tile.crop_top = max(0, -y)
            if tile.children:
                tile.children[0].styles.offset = (0, -tile.crop_top)


class Pictures:
    cache: ImageCache | None = None

    def init_cache(self) -> None:
        uid = self.session.client._self_id
        self.cache = ImageCache(
            self.cfg.data / "thumbnails", f"{self.cfg.account}-{uid}", self.cfg.cache_mb
        )

    async def fetch_image(self, msg: Message, quality: int):
        if not self.api or not self.cache or not msg.image or msg.protected:
            raise ValueError("Просмотр недоступен")
        api = self.api
        return await self.cache.get(
            msg.chat_id,
            msg.image_id or msg.id,
            quality,
            lambda: api.thumbnail(msg.chat_id, msg.id, quality),
        )

    async def view_image(self, msg: Message) -> None:
        if not msg or not msg.image or msg.protected:
            return
        self.status("Открываю изображение…")
        image = await self.fetch_image(msg, 1280)

        async def original():
            path = await self.api.download(
                msg.chat_id, msg.id, self.cfg.downloads, self.progress
            )
            self.status(f"Сохранено · {path}")
            await asyncio.to_thread(media.open_file, path)

        self.status("")
        await self.push_screen_wait(Viewer(image, self.image_mode, original))

    async def picture_settings(self) -> None:
        cfg = self.cfg
        choice = await self.choose(
            "Изображения",
            [
                "Автозагрузка · " + ("вкл" if cfg.autoload else "выкл"),
                f"Качество · {cfg.quality} пикс.",
                f"Режим · {cfg.image_mode} ({self.image_mode})",
                f"Кэш · {cfg.cache_mb} МиБ",
                "Очистить кэш аккаунта",
            ],
        )
        if choice == 0:
            cfg.autoload = not cfg.autoload
        elif choice == 1:
            i = await self.choose("Длинная сторона", ["160", "320", "640"])
            if i is not None:
                cfg.quality = (160, 320, 640)[i]
        elif choice == 2:
            modes = ["auto", "kitty", "sixel", "halfcell", "unicode"]
            i = await self.choose("Режим", modes)
            if i is not None:
                cfg.image_mode = modes[i]
                self.image_mode = self.detected_mode if i == 0 else modes[i]
        elif choice == 3:
            size = await self.ask(
                "МиБ на аккаунт · 0–1024, 0 отключает кэш", str(cfg.cache_mb)
            )
            if not size:
                return
            if not 0 <= int(size) <= 1024:
                raise ValueError
            if self.cache:
                await self.cache.clear()
            cfg.cache_mb = int(size)
            if self.api:
                self.init_cache()
        elif choice == 4:
            if self.cache:
                await self.cache.clear()
                self.status("Кэш очищен")
            else:
                self.status("Сначала войдите в аккаунт")
            return
        else:
            return
        cfg.save()
        self.viewport.clear_tiles()
        self.draw(self.selected().id if self.selected() else None)
