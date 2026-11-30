"""An agent's token: its rule, the part of it that may be shown, and whether it is a caller's
(feature 006, FR-006, FR-020; research R8, R9).

A token is a bearer token Freyja presents to one agent when the agent's card asks for one.
It is held as a ``SecretStr`` everywhere it is kept, and nothing of it but its last four
characters is ever shown, and those only in the Agents routes' answers.
"""

import hmac
from collections.abc import Iterable

from pydantic import SecretStr

from freyja_agent.config import TOKEN

# How many of a token's characters may be shown: the last four (FR-020). A token is at least
# sixteen characters (FR-006), so they are at most a quarter of it.
HINT_LENGTH = 4

__all__ = ["HINT_LENGTH", "TOKEN", "equals_a_callers", "is_a_token", "token_hint"]


def is_a_token(value: str) -> bool:
    """Whether ``value`` keeps the rule of a token: 16 to 4,096 visible ASCII characters."""
    return TOKEN.fullmatch(value) is not None


def token_hint(token: SecretStr | None) -> str | None:
    """The last four characters of ``token``, or None when there is no token."""
    if token is None:
        return None
    return token.get_secret_value()[-HINT_LENGTH:]


def equals_a_callers(token: SecretStr, callers: Iterable[SecretStr]) -> bool:
    """Whether ``token`` is the token of one of ``callers`` (R9), compared in constant time
    for each, and with every caller compared whatever an earlier comparison found."""
    mine = token.get_secret_value().encode()
    found = 0
    for caller in callers:
        found |= hmac.compare_digest(mine, caller.get_secret_value().encode())
    return bool(found)
