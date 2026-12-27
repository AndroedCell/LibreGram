"""Asynchronous login steps shared by both interfaces."""

import asyncio
import re

import portalocker
import qrcode
from telethon import TelegramClient
from telethon.tl.custom import QRLogin

from . import __version__
from .config import Config, validate_account, validate_api
from .db import Accounts, private_file


class SessionBusyError(RuntimeError):
    """Another process holds this session."""


def qr_text(url: str) -> str:
    """Render a QR with white foreground on black, two module rows per cell."""
    code = qrcode.QRCode(border=4)
    code.add_data(url)
    rows = code.get_matrix()
    if len(rows) % 2:
        rows.append([False] * len(rows[0]))
    # A set module is black, i.e. an unlit part of the terminal cell.
    return "\n".join(
        "".join("█▀▄ "[2 * top + bottom] for top, bottom in zip(a, b, strict=True))
        for a, b in zip(rows[::2], rows[1::2], strict=True)
    )


class Session:
    """Scope a cross-process OS lock to one client's entire lifetime."""

    def __init__(self, config: Config) -> None:
        validate_account(config.account)
        self.alias = config.account
        self._config = config
        self._accounts = Accounts(config.data)
        self._path = self._accounts.session_path(self.alias)
        self._lock = portalocker.Lock(self._path.with_suffix(".lock"), timeout=0)
        self._client: TelegramClient | None = None
        self._qr: QRLogin | None = None
        self._lifecycle = asyncio.Lock()

    @property
    def client(self) -> TelegramClient:
        if self._client is None:
            raise RuntimeError("Нет подключения")
        return self._client

    async def connect(self) -> bool:
        async with self._lifecycle:
            validate_api(self._config.api_id, self._config.api_hash)
            if self._client is None:
                try:
                    self._lock.acquire()
                except portalocker.exceptions.AlreadyLocked:
                    raise SessionBusyError("Аккаунт открыт в другом процессе") from None
            try:
                if self._client is None:
                    private_file(self._path)
                    self._client = TelegramClient(
                        str(self._path),
                        self._config.api_id,
                        self._config.api_hash,
                        app_version=__version__,
                        device_model="LibreGram",
                        lang_code="ru",
                        auto_reconnect=True,
                        connection_retries=5,
                        flood_sleep_threshold=30,
                        entity_cache_limit=1000,
                    )
                    self._client.parse_mode = None
                await self.client.connect()
                # get_me distinguishes an unauthorised session from transient
                # RPC failures, which is_user_authorized may conflate.
                ready = await self.client.get_me() is not None
                self._accounts.register(self.alias, ready)
                return ready
            except BaseException:
                await self._disconnect()
                raise

    async def phone(self, number: str) -> None:
        number = re.sub(r"[ ()-]", "", number)
        if not re.fullmatch(r"\+?[0-9]{5,15}", number):
            raise ValueError("Проверьте номер телефона")
        await self.client.send_code_request(number)

    async def code(self, code: str) -> None:
        # Telethon keeps the phone and its code hash until sign_in completes.
        # SessionPasswordNeededError goes directly to the caller in either flow.
        await self.client.sign_in(code=code.strip())
        self._accounts.register(self.alias, True)

    async def password(self, password: str) -> None:
        await self.client.sign_in(password=password)
        self._accounts.register(self.alias, True)

    async def qr(self) -> str:
        self._qr = await self.client.qr_login()
        return self._qr.url

    async def wait_qr(self) -> None:
        qr, self._qr = self._qr, None
        if qr is None:
            raise RuntimeError("Сначала получите QR-код")
        await qr.wait()
        self._accounts.register(self.alias, True)

    async def logout(self) -> None:
        async with self._lifecycle:
            if not await self.client.log_out():
                raise RuntimeError("Telegram не подтвердил выход")
            # log_out disconnects and deletes Telethon's database itself.
            self._client = None
            self._qr = None
            try:
                self._path.unlink(missing_ok=True)
                self._accounts.register(self.alias, False)
            finally:
                self._lock.release()

    async def _disconnect(self) -> None:
        self._qr = None
        try:
            if self._client is not None:
                # Cancellation must not release the lock during SQLite writes.
                done = asyncio.ensure_future(self._client.disconnect())
                try:
                    await asyncio.shield(done)
                except asyncio.CancelledError:
                    await done
                    raise
        finally:
            self._client = None
            self._lock.release()

    async def close(self) -> None:
        async with self._lifecycle:
            await self._disconnect()
