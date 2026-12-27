"""Local SQLite registry. Telethon owns the contents of its session databases."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5


def private_directory(path: Path) -> None:
    """Windows inherits ACLs from the user's non-roaming profile."""
    if path.is_symlink():
        raise ValueError("Каталог LibreGram не должен быть символьной ссылкой")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix":
        path.chmod(0o700)


def private_file(path: Path) -> None:
    if path.is_symlink():
        raise ValueError("Недопустимая символьная ссылка")
    if not path.exists():
        try:
            path.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            # A second launch can create the registry first.
            if path.is_symlink() or not path.is_file():
                raise
    elif not path.is_file():
        raise ValueError("Ожидался обычный файл")
    if os.name == "posix":
        path.chmod(0o600)


class Accounts:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        private_directory(directory)
        self.path = directory / "accounts.sqlite3"
        private_file(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS accounts (alias TEXT PRIMARY KEY)")

    def session_path(self, alias: str) -> Path:
        # A stable file name even on case-insensitive filesystems and for CON, NUL, etc.
        key = uuid5(NAMESPACE_URL, "libregram/account/" + alias).hex
        return self.directory / (key + ".session")

    def aliases(self) -> list[str]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT alias FROM accounts ORDER BY alias")
            return [alias for (alias,) in rows if self.session_path(alias).is_file()]

    def register(self, alias: str, active: bool) -> None:
        sql = (
            "INSERT OR IGNORE INTO accounts VALUES (?)"
            if active
            else "DELETE FROM accounts WHERE alias = ?"
        )
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(sql, (alias,))
