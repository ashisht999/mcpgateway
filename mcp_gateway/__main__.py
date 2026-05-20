"""Entry point: ``python -m mcp_gateway`` or the ``mcp-gateway`` console script."""

from __future__ import annotations

import logging

import uvicorn

from .config import GatewaySettings


def main() -> None:
    settings = GatewaySettings()
    logging.basicConfig(level=settings.log_level.upper())
    uvicorn.run(
        "mcp_gateway.app:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level,
    )


if __name__ == "__main__":
    main()
