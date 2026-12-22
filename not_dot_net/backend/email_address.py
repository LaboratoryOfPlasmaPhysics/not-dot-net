"""The one rule for "this can be an email address"."""

import re

_ADDRESS = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s.]+")


def is_email_address(value: str) -> bool:
    return bool(_ADDRESS.fullmatch(value.strip()))
