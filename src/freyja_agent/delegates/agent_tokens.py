"""An agent's token: its rule, the part of it that may be shown, and whether it is a caller's
(feature 006, FR-006, FR-020; research R8, R9).

A token is a bearer token Freyja presents to one agent when the agent's card asks for one.
It is held as a ``SecretStr`` everywhere it is kept, and nothing of it but its last four
characters is ever shown, and those only in the Agents routes' answers.

A saved agent's token is stored Fernet-encrypted under ``FREYJA_SECRET_KEY``, through the
helpers that protect stored API keys (``llm/secrets.py``), with errors of its own that name a
token and not a key (``TokenSecretMissingError``, ``TokenUnreadableError``).
"""

import hmac
from collections.abc import Iterable

from pydantic import SecretStr

from freyja_agent.config import TOKEN, Settings
from freyja_agent.llm.secrets import KeyUnreadableError, SecretNotConfiguredError, decrypt, encrypt

# How many of a token's characters may be shown: the last four (FR-020). A token is at least
# sixteen characters (FR-006), so they are at most a quarter of it.
HINT_LENGTH = 4

__all__ = [
    "HINT_LENGTH",
    "TOKEN",
    "TokenSecretMissingError",
    "TokenUnreadableError",
    "callers_in_force",
    "decrypt_token",
    "encrypt_token",
    "equals_a_callers",
    "is_a_token",
    "token_hint",
]


class TokenSecretMissingError(RuntimeError):
    """No secret was given to the service, so no agent token can be stored (FR-009)."""

    def __init__(self) -> None:
        super().__init__(
            "No secret protects stored agent tokens: FREYJA_SECRET_KEY is not set, so no "
            "token can be stored."
        )


class TokenUnreadableError(RuntimeError):
    """A stored token cannot be read with the secret the service was given (FR-009)."""

    def __init__(self) -> None:
        super().__init__(
            "The agent's stored token cannot be read with the current FREYJA_SECRET_KEY."
        )


def encrypt_token(token: SecretStr, secret: SecretStr | None) -> str:
    """``token`` as only ``secret`` reads it (research R8)."""
    try:
        return encrypt(token.get_secret_value(), secret)
    except SecretNotConfiguredError:
        pass
    # Raised outside the handler, so the helper's sentence about keys is not kept behind it.
    raise TokenSecretMissingError


def decrypt_token(encrypted: str, secret: SecretStr | None) -> SecretStr:
    """The token ``encrypted`` holds. Raises ``TokenUnreadableError`` when there is no secret, or
    another one, and repeats nothing of either."""
    try:
        return SecretStr(decrypt(encrypted, secret))
    except (SecretNotConfiguredError, KeyUnreadableError):
        pass
    raise TokenUnreadableError


def callers_in_force(settings: Settings) -> list[SecretStr]:
    """The callers' tokens an agent's token must not equal: those the service accepts, so
    none while feature 009 is off, as for an environment agent (R9)."""
    if not settings.a2a_server:
        return []
    return [caller.token for caller in settings.a2a_server_callers.values()]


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
