from telethon import errors


def describe(exc: Exception) -> str:
    from .auth import SessionBusyError

    if isinstance(exc, SessionBusyError):
        return "Сессия занята другим процессом"
    if isinstance(exc, errors.SlowModeWaitError):
        return f"Медленный режим. Отправка через {exc.seconds} с."
    if (
        type(exc).__name__ in ("TopicClosedError", "TopicDeletedError")
        or getattr(exc, "message", None) == "TOPIC_CLOSED"
    ):
        return "Тема закрыта или удалена"
    if isinstance(exc, errors.FloodWaitError):
        return f"Лимит Telegram. Повторите через {exc.seconds} с."
    for kind, text in (
        (errors.ChatSendPlainForbiddenError, "В чате запрещены текстовые сообщения"),
        (errors.ChatGuestSendForbiddenError, "Чтобы писать, вступите в группу"),
        (
            errors.ChatWriteForbiddenError,
            "В этом чате у вас нет права отправлять сообщения",
        ),
        (errors.UserBannedInChannelError, "Администратор ограничил отправку сообщений"),
        (
            errors.SlowModeMultiMsgsDisabledError,
            "В медленном режиме отправляйте по одному сообщению",
        ),
        (errors.PhoneCodeInvalidError, "Неверный код"),
        (errors.PhoneCodeExpiredError, "Код истёк. Войдите заново"),
        (errors.PasswordHashInvalidError, "Неверный пароль"),
        (errors.PhoneNumberInvalidError, "Проверьте номер телефона"),
        (errors.ApiIdInvalidError, "Проверьте API_ID и API_HASH"),
        (errors.UnauthorizedError, "Нужно войти в аккаунт"),
        (errors.ForbiddenError, "Нет прав на это действие"),
        (errors.RPCError, "Telegram отклонил запрос"),
        (FileNotFoundError, "Файл или программа не найдены"),
        (PermissionError, "Нет доступа"),
        (TimeoutError, "Время ожидания истекло"),
        (OSError, "Ошибка сети или ввода-вывода"),
        (ValueError, "Проверьте введённые данные"),
    ):
        if isinstance(exc, kind):
            return text
    return "Операция не выполнена"
