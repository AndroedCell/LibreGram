"""Per-user TOML settings and account selection."""

import os
import re
import tomllib
from pathlib import Path
from tempfile import NamedTemporaryFile

import platformdirs
import tomli_w

from .db import Accounts, private_directory, private_file


class ConfigError(ValueError):
    """Invalid settings, safe to report without including their contents."""


def validate_account(alias: str) -> None:
    if not isinstance(alias, str) or not re.fullmatch(r"[\w-]{1,48}", alias):
        raise ConfigError(
            "Имя аккаунта: от 1 до 48 букв, цифр, дефисов или подчёркиваний"
        )


def validate_api(api_id: int, api_hash: str) -> None:
    if type(api_id) is not int or not 0 < api_id <= 2**31 - 1:
        raise ConfigError("API_ID должен быть целым числом от 1 до 2147483647")
    if not isinstance(api_hash, str) or not re.fullmatch(r"[a-fA-F0-9]{32}", api_hash):
        raise ConfigError("API_HASH должен содержать 32 шестнадцатеричных символа")


def _string_table(table: object) -> dict[str, str]:
    if not isinstance(table, dict) or not all(
        isinstance(v, str) for v in table.values()
    ):
        raise ConfigError("Ожидалась таблица строк в config.toml")
    return table


def _validate_theme(theme: dict[str, str | bool]) -> None:
    from textual.color import Color, ColorParseError

    if not isinstance(theme, dict) or not isinstance(theme.get("dark", True), bool):
        raise ConfigError("Проверьте таблицу темы и параметр dark")
    for key in ("primary", "background", "surface", "foreground"):
        if key in theme:
            value = theme[key]
            if not isinstance(value, str):
                raise ConfigError("Цвет темы должен быть строкой")
            try:
                Color.parse(value)
            except (ColorParseError, ValueError):
                raise ConfigError("Некорректный цвет темы") from None


class Config:
    """Optional explicit directories let callers isolate tests from production data."""

    def __init__(self, path: Path | None = None, data: Path | None = None) -> None:
        self.path = (
            path
            or platformdirs.user_config_path("libregram", appauthor=False)
            / "config.toml"
        )
        self.data = data or platformdirs.user_data_path("libregram", appauthor=False)
        private_directory(self.path.parent)
        private_directory(self.data)
        values = {}
        if self.path.exists():
            private_file(self.path)
            try:
                with self.path.open("rb") as stream:
                    values = tomllib.load(stream)
            except (tomllib.TOMLDecodeError, UnicodeError):
                raise ConfigError("Ошибка формата config.toml") from None

        self.api_id: int = values.get("api_id", 0)
        self.api_hash: str = values.get("api_hash", "")
        self.account: str = values.get("account", "default")
        self.theme: str = values.get("theme", "libregram-dark")
        self.vim: bool = values.get("vim", False)
        self.autoload: bool = values.get("autoload", True)
        self.quality: int = values.get("quality", 320)
        self.cache_mb: int = values.get("cache_mb", 64)
        self.image_mode: str = values.get("image_mode", "auto")
        self.keys = _string_table(values.get("keys", {}))
        themes = values.get("themes", {})
        if not isinstance(themes, dict):
            raise ConfigError("Ожидалась таблица themes в config.toml")
        self.themes: dict[str, dict[str, str | bool]] = themes
        downloads = values.get("downloads", "")
        if not isinstance(downloads, str):
            raise ConfigError("Недопустимое значение downloads")
        self.downloads = (
            Path(downloads).expanduser() if downloads else self.data / "downloads"
        )
        self._validate()

    def _validate(self) -> None:
        validate_account(self.account)
        if (
            not isinstance(self.autoload, bool)
            or self.quality not in (160, 320, 640)
            or type(self.quality) is not int
        ):
            raise ConfigError("Проверьте autoload и quality")
        if type(self.cache_mb) is not int or not 0 <= self.cache_mb <= 1024:
            raise ConfigError("Допустимый размер кэша 0–1024 МиБ")
        if self.image_mode not in ("auto", "kitty", "sixel", "halfcell", "unicode"):
            raise ConfigError("Проверьте image_mode")
        for theme in self.themes.values():
            _validate_theme(theme)
        if self.api_id != 0 or self.api_hash != "" or type(self.api_id) is not int:
            validate_api(self.api_id, self.api_hash)
        if not isinstance(self.theme, str) or not isinstance(self.vim, bool):
            raise ConfigError("Проверьте параметры theme и vim в config.toml")

    def save(self) -> None:
        self._validate()
        settings = {
            "api_id": self.api_id,
            "api_hash": self.api_hash,
            "account": self.account,
            "theme": self.theme,
            "vim": self.vim,
            "downloads": str(self.downloads),
            "autoload": self.autoload,
            "quality": self.quality,
            "cache_mb": self.cache_mb,
            "image_mode": self.image_mode,
            "keys": self.keys,
            "themes": self.themes,
        }
        # Write and replace on the same filesystem. NamedTemporaryFile is private.
        tmp = None
        try:
            with NamedTemporaryFile(dir=self.path.parent, delete=False) as stream:
                tmp = Path(stream.name)
                tomli_w.dump(settings, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)

    def accounts(self) -> list[str]:
        return Accounts(self.data).aliases()
