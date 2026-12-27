"""No live service or credentials are used in command-line tests."""

import io
import json
import logging
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock

import pytest
from telethon.errors import FloodWaitError, SessionPasswordNeededError

from libregram import cli
from libregram.config import Config
from libregram.models import Chat, Message


@pytest.fixture
def local(monkeypatch, tmp_path):
    level = logging.root.manager.disable
    cfg = Config(tmp_path / "cfg" / "config.toml", tmp_path / "data")
    cfg.api_id = 123456
    cfg.api_hash = "b" * 32
    cfg.accounts = lambda: ["default", "тест"]
    monkeypatch.setattr(cli, "Config", lambda: cfg)
    session = AsyncMock()
    session.connect.return_value = True
    monkeypatch.setattr(cli, "Session", Mock(return_value=session))
    api = AsyncMock()
    monkeypatch.setattr(cli, "API", Mock(return_value=api))
    try:
        yield cfg, session, api
    finally:
        logging.disable(level)


@pytest.fixture
def sample():
    return Message(17, -10001, "Лена", "Привет", datetime.now(UTC))


def test_config_and_accounts_do_not_connect(local, capsys):
    cfg, session, _ = local
    for cmd in "doctor", "config", "accounts":
        assert cli.main(["--json", cmd]) == 0
        data = capsys.readouterr().out
        assert cfg.api_hash not in data and str(cfg.api_id) not in data
        assert json.loads(data)
    assert cli.main(["accounts", "--use", "тест"]) == 0
    assert Config(cfg.path, cfg.data).account == "тест"
    session.connect.assert_not_called()


def test_stdin(local, monkeypatch, capsys, sample):
    _, session, api = local
    api.send.return_value = sample
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("один\nдва\n"))
    assert cli.main(["send", "@user", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["id"] == 17
    api.send.assert_awaited_once_with("@user", "один\nдва")
    session.close.assert_awaited_once()


def test_file(local, tmp_path, sample):
    _, session, api = local
    api.send_file.return_value = sample
    path = tmp_path / "тест.txt"
    assert cli.main(["send-file", "me", str(path)]) == 1
    session.connect.assert_not_called()
    path.write_text("привет", encoding="utf-8")
    assert cli.main(["send-file", "me", str(path)]) == 0
    api.send_file.assert_awaited_once_with("me", path)


def test_chats_terminal_control(local, capsys):
    _, _, api = local
    api.dialogs.return_value = [Chat(23, "Уют\x1b[2J\x9b", 8)]
    assert cli.main(["chats", "--limit", "10", "--folder", "1"]) == 0
    api.dialogs.assert_awaited_once_with(limit=10, offset=0, folder=1)
    output = capsys.readouterr().out
    assert "Уют" in output and "(8)" in output
    assert "\x1b" not in output and "\x9b" not in output


def test_read_and_search(local, capsys, sample):
    _, _, api = local
    api.history.return_value = [sample]
    api.search.return_value = [sample]
    assert cli.main(["read", "-10001", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["text"] == "Привет"
    assert cli.main(["search", "Прив"]) == 0
    api.search.assert_awaited_once_with("Прив", limit=50)
    assert "Лена" in capsys.readouterr().out
    api.mark_read.assert_awaited_once_with(-10001, 17)


@pytest.mark.parametrize("qr", [True, False])
def test_new_login_then_logout(local, monkeypatch, capsys, qr):
    cfg, session, _ = local
    cfg.api_id, cfg.api_hash = 0, ""
    session.connect.return_value = False
    answers = ["322", "a" * 32]
    if qr:
        monkeypatch.setattr(cli.sys.stderr, "isatty", lambda: True)
        session.qr.return_value = "tg://login?token=xyz"
        session.wait_qr.side_effect = SessionPasswordNeededError(None)
        monkeypatch.setattr(cli, "qr_text", lambda url: "qr")
    else:
        answers.extend(["+1234", "987654"])
        session.code.side_effect = SessionPasswordNeededError(None)
    answers.append("2fa-password")
    monkeypatch.setattr(cli, "_prompt", Mock(side_effect=answers))
    assert (
        cli.main(["login", "--account", "тест", "--json"] + (["--qr"] if qr else []))
        == 0
    )
    result = capsys.readouterr()
    assert json.loads(result.out)["account"] == "тест"
    assert Config(cfg.path, cfg.data).account == "тест"
    for secret in answers:
        assert secret not in result.out + result.err
    if qr:
        session.wait_qr.assert_awaited_once()
    else:
        session.phone.assert_awaited_once_with("+1234")
        session.code.assert_awaited_once_with("987654")
    session.password.assert_awaited_once_with("2fa-password")
    session.connect.return_value = True
    assert cli.main(["logout"]) == 0
    session.logout.assert_awaited_once()


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (OSError("private"), "сети"),
        (FloodWaitError(None, capture=33), "33"),
        (RuntimeError("private"), "выполнена"),
    ],
)
def test_network_failure_is_redacted(local, capsys, caplog, exc, expected):
    _, session, _ = local

    async def fail():
        logging.getLogger("telethon").error("private")
        raise exc

    session.connect.side_effect = fail
    assert cli.main(["--json", "send", "me", "private"]) == 1
    session.close.assert_awaited_once()
    result = capsys.readouterr()
    assert not result.out
    assert expected in json.loads(result.err)["error"]
    assert "private" not in result.err + caplog.text


@pytest.mark.parametrize("payload", [" ", "я" * 4097])
def test_invalid_stdin_stops_before_connect(local, monkeypatch, payload):
    _, session, api = local
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(payload))
    assert cli.main(["send", "me", "-"]) == 1
    session.connect.assert_not_called()
    api.send.assert_not_called()


def test_busy_session(local, capsys):
    from libregram.auth import SessionBusyError

    _, session, _ = local
    session.connect.side_effect = SessionBusyError("sensitive")
    assert cli.main(["login"]) == 1
    captured = capsys.readouterr()
    assert "занята" in captured.err and "sensitive" not in captured.err


def test_parser_never_echoes_malformed_outgoing_messages(local, capsys):
    with pytest.raises(SystemExit) as result:
        cli.main(["send", "me", "hello", "private"])
    assert result.value.code == 2
    assert "private" not in capsys.readouterr().err


def test_login_qr_not_written_to_log(local, monkeypatch, capsys):
    _, session, _ = local
    session.connect.return_value = False
    monkeypatch.setattr(cli.sys.stderr, "isatty", lambda: False)
    assert cli.main(["login", "--qr"]) == 1
    assert "терминал" in capsys.readouterr().err
    session.qr.assert_not_called()
    session.close.assert_awaited_once()
