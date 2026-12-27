"""Offline tests for local credentials, locks and Telethon authentication flows."""

import asyncio
import os
from pathlib import Path
from stat import S_IMODE
from unittest.mock import AsyncMock, Mock

import pytest
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError

from libregram import auth
from libregram.auth import Session, SessionBusyError, qr_text
from libregram.config import Config, validate_account, validate_api


@pytest.fixture
def cfg(tmp_path: Path) -> Config:
    result = Config(tmp_path / "conf" / "config.toml", tmp_path / "data")
    result.api_id = 1234
    result.api_hash = "ab" * 16
    return result


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    fake = AsyncMock()
    fake.get_me.return_value = None
    monkeypatch.setattr(auth, "TelegramClient", Mock(return_value=fake))
    return fake


def test_config_roundtrip(cfg: Config) -> None:
    cfg.account = "личный"
    cfg.keys["help"] = "f7"
    cfg.themes["осень"] = {"primary": "#b8683a"}
    cfg.vim = True
    cfg.save()
    loaded = Config(cfg.path, cfg.data)
    assert loaded.__dict__ == cfg.__dict__
    assert cfg.accounts() == []
    if os.name == "posix":
        for path in (cfg.data, cfg.path.parent):
            assert S_IMODE(path.stat().st_mode) == 0o700
        assert S_IMODE(cfg.path.stat().st_mode) == 0o600
    cfg.api_hash = "broken"
    with pytest.raises(ValueError):
        cfg.save()
    assert Config(cfg.path, cfg.data).api_hash == loaded.api_hash


@pytest.mark.parametrize(
    "alias", ["../root", "dir/user", "", ".", "x" * 49, "a\nb", "a\\b"]
)
def test_invalid_account(alias: str) -> None:
    with pytest.raises(ValueError):
        validate_account(alias)


@pytest.mark.parametrize("api_id", [0, -1, 2**31, True])
def test_invalid_api(api_id: int) -> None:
    with pytest.raises(ValueError):
        validate_api(api_id, "dd" * 16)


@pytest.mark.asyncio
async def test_phone_and_password(cfg: Config, client: AsyncMock, caplog) -> None:
    session = Session(cfg)
    assert not await session.connect()
    await session.phone("+123 456 789")
    client.send_code_request.assert_awaited_once_with("+123456789")
    client.sign_in.side_effect = [SessionPasswordNeededError(request=None), object()]
    with pytest.raises(SessionPasswordNeededError):
        await session.code("1753417")
    assert not cfg.accounts()
    await session.password("never-save-this")
    client.sign_in.assert_awaited_with(password="never-save-this")
    assert cfg.accounts() == ["default"]
    await session.close()
    cfg.save()
    for secret in ("+123456789", "1753417", "never-save-this"):
        assert secret not in caplog.text
        for path in [cfg.path, *cfg.data.iterdir()]:
            assert secret.encode() not in path.read_bytes()


@pytest.mark.asyncio
async def test_login_qr(cfg: Config, client: AsyncMock) -> None:
    session = Session(cfg)
    await session.connect()
    url = "tg://login?token=offline"
    qr = client.qr_login.return_value
    qr.url = url
    qr.wait.side_effect = [TimeoutError(), object()]
    assert await session.qr() == url
    rows = qr_text(url).splitlines()
    assert len(rows) * 2 == len(rows[0]) + 1
    assert set(rows[0]) == {"█"}
    with pytest.raises(TimeoutError):
        await session.wait_qr()
    assert cfg.accounts() == []
    await session.qr()
    await session.wait_qr()
    assert cfg.accounts() == ["default"]
    client.log_out.return_value = False
    with pytest.raises(RuntimeError):
        await session.logout()
    assert cfg.accounts() == ["default"]
    client.log_out.return_value = True
    await session.logout()
    await session.close()
    assert not cfg.accounts()
    assert not list(cfg.data.glob("*.session"))


@pytest.mark.asyncio
async def test_session_lock_and_recovery(cfg: Config, client: AsyncMock) -> None:
    owner, other = Session(cfg), Session(cfg)
    client.connect.side_effect = [ConnectionError(), None, None, None]
    client.get_me.return_value = object()
    with pytest.raises(ConnectionError):
        await owner.connect()
    client.disconnect.assert_awaited_once()
    assert await other.connect()
    with pytest.raises(SessionBusyError):
        await owner.connect()
    cfg.account = "work"
    work = Session(cfg)
    assert await work.connect()
    assert cfg.accounts() == ["default", "work"]
    await other.close()
    await owner.connect()
    await owner.close()
    await work.close()


@pytest.mark.asyncio
async def test_real_sqlite_session(
    cfg: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Real Telethon session initialization; no Telegram traffic.
    monkeypatch.setattr(TelegramClient, "connect", AsyncMock())
    monkeypatch.setattr(TelegramClient, "get_me", AsyncMock(return_value=None))
    session = Session(cfg)
    assert not await session.connect()
    await session.close()
    (path,) = cfg.data.glob("*.session")
    assert path.read_bytes().startswith(b"SQLite format 3")
    if os.name == "posix":
        assert S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.asyncio
async def test_cancelled_close_holds_lock(cfg: Config, client: AsyncMock) -> None:
    owner, other = Session(cfg), Session(cfg)
    await owner.connect()
    started, release = asyncio.Event(), asyncio.Event()

    async def wait_for_flush() -> None:
        started.set()
        await release.wait()

    client.disconnect.side_effect = wait_for_flush
    task = asyncio.create_task(owner.close())
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    with pytest.raises(SessionBusyError):
        await other.connect()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    await other.connect()
    await other.close()


def test_custom_light_theme(cfg: Config) -> None:
    cfg.themes["ice"] = {"primary": "#483f8f", "dark": False}
    cfg.save()
    assert Config(cfg.path, cfg.data).themes == cfg.themes
    cfg.themes["ice"]["surface"] = "not-a-colour"
    with pytest.raises(ValueError):
        cfg.save()


@pytest.mark.skipif(
    os.name != "posix", reason="Creating symlinks on Windows may require privileges"
)
@pytest.mark.asyncio
async def test_reject_session_symlink(cfg: Config, client: AsyncMock) -> None:
    from libregram.db import Accounts

    cfg.save()
    path = Accounts(cfg.data).session_path(cfg.account)
    path.symlink_to(cfg.path)
    with pytest.raises(ValueError):
        await Session(cfg).connect()
    client.connect.assert_not_awaited()


@pytest.mark.asyncio
async def test_session_locked_across_processes(cfg: Config, client: AsyncMock) -> None:
    import sys

    owner = Session(cfg)
    await owner.connect()
    try:
        (lockfile,) = cfg.data.glob("*.lock")
        contender = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            """
import portalocker, sys
try:
    with portalocker.Lock(sys.argv[1], timeout=0):
        sys.exit(1)
except portalocker.exceptions.AlreadyLocked:
    pass
""",
            str(lockfile),
        )
        assert await asyncio.wait_for(contender.wait(), timeout=10) == 0
    finally:
        await owner.close()
