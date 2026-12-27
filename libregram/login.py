import asyncio

from telethon import events
from telethon.errors import (
    PasswordHashInvalidError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
)

from .api import API
from .auth import Session, qr_text
from .config import validate_account, validate_api
from .dialogs import Dialog
from .errors import describe


class Login:
    """User-driven setup. Only a single session lives at any time."""

    async def credentials(self) -> bool:
        api_id = await self.ask(
            "Telegram API · API_ID",
            body="LibreGram использует Telegram API. Создайте приложение на my.telegram.org и введите собственные данные.",
        )
        if not api_id:
            return False
        secret = await self.ask("API_HASH", secret=True)
        if not secret:
            return False
        validate_api(int(api_id), secret)
        self.cfg.api_id, self.cfg.api_hash = int(api_id), secret
        self.cfg.save()
        return True

    async def scan(self) -> bool:
        url = await self.session.qr()
        screen = Dialog(
            "Telegram → Устройства → Подключить устройство", body=qr_text(url), qr=True
        )
        closed = self.push_screen(screen, wait_for_dismiss=True)
        task = asyncio.create_task(self.session.wait_qr())
        try:
            await asyncio.wait([closed, task], return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                task.result()
                return True
            return False
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if self.screen is screen:
                screen.dismiss()

    async def authorize(self) -> bool:
        method = await self.choose(
            "Вход · Telegram API",
            ["По номеру телефона", "QR-код", "Изменить API_ID и API_HASH"],
        )
        if method is None:
            return False
        if method == 2:
            if await self.credentials():
                await self.start_account()
            return False
        try:
            if method == 1:
                return await self.scan()
            number = await self.ask("Номер телефона с кодом страны")
            if not number:
                return False
            await self.session.phone(number)
            while code := await self.ask("Код подтверждения", secret=True):
                try:
                    await self.session.code(code)
                    return True
                except PhoneCodeInvalidError as exc:
                    self.notify(describe(exc))
        except SessionPasswordNeededError:
            while password := await self.ask(
                "Пароль двухфакторной защиты", secret=True
            ):
                try:
                    await self.session.password(password)
                    return True
                except PasswordHashInvalidError as exc:
                    self.notify(describe(exc))
        return False

    async def close_session(self) -> None:
        self.api = None
        self.cache = None
        if self.session:
            await self.session.close()
            self.session = None

    async def start_account(self) -> None:
        await self.close_session()
        self.reset_data()
        try:
            if not self.cfg.api_id and not await self.credentials():
                self.status("F2 · Войти")
                return
            self.status("Подключение…")
            self.session = Session(self.cfg)
            if not await self.session.connect() and not await self.authorize():
                if not self.api:
                    await self.close_session()
                    self.status("F2 · Войти")
                return
        except BaseException:
            await self.close_session()
            raise
        self.cfg.save()
        # Surface SLOWMODE_WAIT immediately instead of silently retrying a send.
        self.session.client.flood_sleep_threshold = 0
        self.api = API(self.session.client)
        self.api.listen(self.receive)
        self.init_cache()
        self.session.client.add_event_handler(self.receipt, events.MessageRead())
        await self.list_chats()

    async def accounts(self) -> None:
        names = self.cfg.accounts()
        actions = (
            ["Войти / добавить", "Завершить сеанс"]
            if self.api
            else ["Войти / добавить"]
        )
        choice = await self.choose("Аккаунты · " + self.cfg.account, names + actions)
        if choice is None:
            return
        if choice == len(names) + 1:
            if await self.confirm("Выйти из " + self.cfg.account + "?"):
                if self.cache:
                    await self.cache.clear()
                await self.session.logout()
                await self.close_session()
                self.reset_data()
                self.status("F2 · Войти")
            return
        alias = (
            names[choice]
            if choice < len(names)
            else await self.ask(
                "Имя аккаунта на этом компьютере",
                value=self.cfg.account if not self.api else "",
            )
        )
        if alias:
            validate_account(alias)
            self.cfg.account = alias
            await self.start_account()
