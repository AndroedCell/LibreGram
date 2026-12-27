import logging
import re

_CONTROLS = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def clean(value: str) -> str:
    return _CONTROLS.sub("", value)


def setup() -> None:
    logging.disable(logging.CRITICAL)
