"""Bearer-token authentication for the gateway itself.

This is gateway-edge auth (who may call the gateway). It is distinct from
*auth delegation*, which is how the gateway authenticates to downstream tools
(see :mod:`mcp_gateway.executor`).
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import GatewaySettings
from .errors import UnauthorizedError


@dataclass(frozen=True)
class Principal:
    """The authenticated identity behind a request."""

    key_id: str  # masked form of the API key, safe to log
    role: str  # "admin" or "caller"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def _mask(token: str) -> str:
    return token[:4] + "***" if len(token) > 4 else "***"


class Authenticator:
    """Resolves an ``Authorization`` header into a :class:`Principal`."""

    def __init__(self, settings: GatewaySettings) -> None:
        self._admin_keys = settings.admin_key_set()
        self._caller_keys = settings.caller_key_set()

    def authenticate(self, authorization: str | None) -> Principal:
        if not authorization:
            raise UnauthorizedError("missing Authorization header")

        parts = authorization.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise UnauthorizedError("Authorization header must be 'Bearer <api-key>'")

        token = parts[1].strip()
        if token in self._admin_keys:
            return Principal(key_id=_mask(token), role="admin")
        if token in self._caller_keys:
            return Principal(key_id=_mask(token), role="caller")
        raise UnauthorizedError("invalid API key")
