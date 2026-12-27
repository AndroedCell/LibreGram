"""Terminal commands. Only login prompts for credentials. stdout is scriptable."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import platform
import shutil
import sqlite3
import sys
import warnings
from dataclasses import asdict
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, NoReturn

from telethon import __version__ as telethon_version
from telethon.errors import SessionPasswordNeededError

from . import __version__, security
from .api import API
from .auth import Session, qr_text
from .config import Config, validate_account
from .errors import describe
from .models import Chat, Message


class CommandError(Exception):
    """A local diagnostic containing no session or user data."""


class _Parser(argparse.ArgumentParser):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(add_help=False, allow_abbrev=False, **kwargs)
        self.add_argument("-h", "--help", action="help", help="показать справку")

    def error(self, message: str) -> NoReturn:
        # argparse may include the entire outgoing message in a diagnostic.
        self.print_usage(sys.stderr)
        self.exit(2, f"Проверьте параметры. Справка: {self.prog} --help\n")


def _limit(value: str) -> int:
    n = int(value)
    if not 1 <= n <= 500:
        raise argparse.ArgumentTypeError("допустимо от 1 до 500")
    return n


def _peer(value: str) -> str | int:
    if value.removeprefix("-").isdecimal():
        return int(value)
    return value


def parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--account", metavar="ИМЯ", help="локальное имя аккаунта")
    common.add_argument("--json", action="store_true", help="ответ в формате JSON")
    root = _Parser(
        prog="libregram",
        parents=[common],
        description="LibreGram — терминальный клиент Telegram. Без команды открывается интерфейс.",
    )
    root.add_argument(
        "--version",
        action="version",
        version=f"LibreGram {__version__}",
        help="показать версию",
    )
    commands = root.add_subparsers(dest="command", metavar="КОМАНДА")

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        return commands.add_parser(
            name, help=help_text, description=help_text, parents=[common]
        )

    login = add("login", "Войти в аккаунт и сделать его основным")
    login.add_argument("--qr", action="store_true", help="войти по QR-коду")
    add("logout", "Завершить выбранную сессию Telegram")
    accounts = add("accounts", "Показать локальные аккаунты")
    accounts.add_argument("--use", metavar="ИМЯ", help="выбрать основной аккаунт")
    chats = add("chats", "Показать диалоги")
    chats.add_argument("--offset", type=int, default=0, help="пропустить N диалогов")
    chats.add_argument("--folder", type=int, help="ID папки (0 — основные, 1 — архив)")
    read = add("read", "Получить сообщения и отметить их прочитанными")
    read.add_argument("--before", type=int, default=0, help="сообщения до этого ID")
    send = add("send", "Отправить сообщение")
    upload = add("send-file", "Отправить файл")
    for sub in read, send, upload:
        sub.add_argument("peer", type=_peer, help="@username, числовой ID или me")
    send.add_argument("text", nargs="?", help="текст (пропуск или - для stdin)")
    upload.add_argument("path", type=Path, help="путь к файлу")
    search = add("search", "Искать сообщения во всех диалогах")
    search.add_argument("query", help="строка поиска")
    for sub in chats, read, search:
        sub.add_argument(
            "--limit", type=_limit, default=50, help="число записей (1–500)"
        )
    add("config", "Показать пути и настройки без секретов")
    add("doctor", "Локальная диагностика без подключения к Telegram")
    return root


def _prompt(label: str, *, hidden: bool = False) -> str:
    if hidden:
        # Do not fall back to echoed input on an unsuitable terminal.
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                return getpass.getpass(label, stream=sys.stderr)
            except getpass.GetPassWarning:
                raise CommandError("Для скрытого ввода нужен терминал") from None
    print(label, file=sys.stderr, end="", flush=True)
    return input().strip()


async def _login(session: Session, qr: bool) -> None:
    try:
        if qr:
            if not sys.stderr.isatty():
                raise CommandError("Для безопасного вывода QR-кода нужен терминал")
            print(
                "Telegram → Настройки → Устройства → Подключить устройство",
                file=sys.stderr,
            )
            print(qr_text(await session.qr()), file=sys.stderr)
            await session.wait_qr()
        else:
            await session.phone(_prompt("Телефон с кодом страны: "))
            await session.code(_prompt("Код подтверждения: ", hidden=True).strip())
    except SessionPasswordNeededError:
        await session.password(_prompt("Пароль 2FA: ", hidden=True))


def _text(args: argparse.Namespace) -> str:
    text = args.text
    if text is None or text == "-":
        if sys.stdin.isatty():
            print("Введите текст, завершите ввод сигналом EOF", file=sys.stderr)
        # Bound the read even for streams with no EOF. Allow a trailing newline.
        text = sys.stdin.read(4098).removesuffix("\n")
    if len(text) > 4096:
        raise CommandError("Сообщение длиннее 4096 символов")
    if not text.strip():
        raise CommandError("Нельзя отправить пустое сообщение")
    return text


def _message(item: Message) -> dict[str, Any]:
    result = asdict(item)
    result["date"] = item.date.astimezone().isoformat(timespec="seconds")
    return result


def _render(item: Chat | Message) -> str:
    if isinstance(item, Chat):
        unread = f" ({item.unread})" if item.unread else ""
        return f"{item.id}  {item.title}{unread}"
    timestamp = item.date.astimezone().strftime("%Y-%m-%d %H:%M")
    body = item.text
    if item.media:
        body += f" [{item.media}, {item.size} Б]"
    if item.poll:
        body += "\n" + "\n".join(
            f"{n}. {label}" for n, label in enumerate(item.poll, 1)
        )
    if item.reactions:
        body += f"  {item.reactions}"
    return f"{timestamp}  {item.chat_id}/{item.id}  {item.sender}: {body}"


def _output(data: Any, plain: str, as_json: bool) -> None:
    # JSON escapes C0 code points, but leaves C1 sequences intact by default.
    if as_json:
        print(json.dumps(data, ensure_ascii=True))
    elif plain:
        print(security.clean(plain))


def _progress(sent: int, total: int) -> None:
    if total:
        print(
            f"\rОтправка {100 * sent // total:3d} %",
            end="",
            file=sys.stderr,
            flush=True,
        )


async def _remote(cfg: Config, args: argparse.Namespace, as_json: bool) -> None:
    cmd = args.command
    if cmd == "login":
        if not cfg.api_id or not cfg.api_hash:
            print(
                "Получите данные приложения на https://my.telegram.org/apps",
                file=sys.stderr,
            )
            cfg.api_id = int(_prompt("API_ID: "))
            cfg.api_hash = _prompt("API_HASH: ", hidden=True).strip()
    elif cfg.account not in cfg.accounts() or not cfg.api_id or not cfg.api_hash:
        raise CommandError("Сначала выполните libregram login")
    if cmd == "send":
        text = _text(args)
    if cmd == "send-file":
        path = args.path.expanduser()
        if not path.is_file():
            raise CommandError("Укажите обычный файл")
    if cmd == "chats" and args.offset < 0:
        raise CommandError("Смещение не может быть отрицательным")
    if cmd == "read" and args.before < 0:
        raise CommandError("Укажите положительный ID")
    session = Session(cfg)
    try:
        authorized = await session.connect()
        if cmd == "login":
            if not authorized:
                await _login(session, args.qr)
            cfg.save()
            _output({"account": cfg.account}, f"Вход выполнен • {cfg.account}", as_json)
            return
        if not authorized:
            raise CommandError("Сессия недействительна. Выполните libregram login")
        if cmd == "logout":
            await session.logout()
            _output(
                {"logout": cfg.account}, f"Сессия завершена • {cfg.account}", as_json
            )
            return

        api = API(session.client)
        if cmd == "chats":
            dialogs = await api.dialogs(
                limit=args.limit, offset=args.offset, folder=args.folder
            )
            _output(
                [asdict(c) for c in dialogs], "\n".join(map(_render, dialogs)), as_json
            )
        elif cmd in ("read", "search"):
            if cmd == "search":
                messages = await api.search(args.query, limit=args.limit)
            else:
                messages = await api.history(
                    args.peer, limit=args.limit, before=args.before
                )
            _output(
                [_message(m) for m in messages],
                "\n".join(map(_render, reversed(messages))),
                as_json,
            )
            if cmd == "read":
                if not as_json and sys.stdout.isatty():
                    for ad in messages:
                        if ad.id == 0:
                            await api.view_ad(ad.chat_id)
                newest = max((m.id for m in messages), default=0)
                if newest:
                    await api.mark_read(args.peer, newest)
        else:
            if cmd == "send":
                sent = await api.send(args.peer, text)
            elif not as_json and sys.stderr.isatty():
                try:
                    sent = await api.send_file(args.peer, path, progress=_progress)
                finally:
                    print(file=sys.stderr)
            else:
                sent = await api.send_file(args.peer, path)
            _output(_message(sent), f"Отправлено • {sent.id}", as_json)
    finally:
        await session.close()


def _local(cfg: Config, args: argparse.Namespace, as_json: bool) -> None:
    if args.command == "accounts":
        names = cfg.accounts()
        if args.use:
            if args.use not in names:
                raise CommandError("Нет такого аккаунта")
            cfg.account = args.use
            cfg.save()
        current = cfg.account if cfg.account in names else None
        rows = [("* " if name == current else "  ") + name for name in names]
        _output(
            {"accounts": names, "current": current},
            "\n".join(rows) or "Нет аккаунтов",
            as_json,
        )
        return

    data = {
        "config": str(cfg.path),
        "data": str(cfg.data),
        "downloads": str(cfg.downloads),
        "account": cfg.account,
        "theme": cfg.theme,
        "vim": cfg.vim,
        "api_configured": bool(cfg.api_id and cfg.api_hash),
    }
    if args.command == "doctor":
        try:
            textual_version = version("textual")
        except PackageNotFoundError:
            textual_version = "?"
        data.update(
            libregram=__version__,
            python=platform.python_version(),
            os=platform.system(),
            machine=platform.machine(),
            telethon=telethon_version,
            textual=textual_version,
            sqlite=sqlite3.sqlite_version,
            mpv=bool(shutil.which("mpv")),
            terminal=sys.stdout.isatty(),
            accounts=len(cfg.accounts()),
        )
    _output(data, "\n".join(f"{key} = {value}" for key, value in data.items()), as_json)


def main(argv: list[str] | None = None) -> int:
    security.setup()
    args = parser().parse_args(argv)
    as_json = getattr(args, "json", False)
    try:
        cfg = Config()
        if hasattr(args, "account"):
            validate_account(args.account)
            cfg.account = args.account
        if args.command is None:
            if as_json:
                raise CommandError("Укажите команду для --json")
            from .ui import run

            run(cfg)
        elif args.command in ("config", "doctor", "accounts"):
            _local(cfg, args, as_json)
        else:
            asyncio.run(_remote(cfg, args, as_json))
    except (KeyboardInterrupt, EOFError):
        return 130
    except Exception as exc:  # noqa: BLE001 - redact third-party errors at the CLI boundary.
        message = str(exc) if isinstance(exc, CommandError) else describe(exc)
        print(json.dumps({"error": message}) if as_json else message, file=sys.stderr)
        return 1
    return 0
