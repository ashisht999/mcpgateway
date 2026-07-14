"""Runtime configuration, loaded from environment variables (or a .env file)."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_ADMIN_KEY = "dev-admin-key"
_DEV_CALLER_KEY = "dev-caller-key"


class GatewaySettings(BaseSettings):
    """All settings are read from ``MCP_GATEWAY_*`` environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="MCP_GATEWAY_", env_file=".env", extra="ignore"
    )

    host: str = "127.0.0.1"
    port: int = 8080
    log_level: str = "info"

    # SQLite file backing the registry, upstreams, and secrets. Use ":memory:"
    # for an ephemeral, non-persistent store.
    db_path: str = "mcp_gateway.db"

    # Comma-separated API keys. Admin keys may register/unregister tools.
    admin_keys: str = _DEV_ADMIN_KEY
    caller_keys: str = _DEV_CALLER_KEY

    # Rate limiting.
    global_requests_per_minute: int = 240
    default_tool_rate_limit_per_minute: int = 60

    # Execution.
    default_tool_timeout_seconds: float = 30.0
    max_tool_timeout_seconds: float = 60.0

    # Semantic tool resolution. When an OpenAI API key is set the router ranks
    # tools by embedding similarity; otherwise it falls back to token overlap.
    openai_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    embedding_base_url: str = "https://api.openai.com/v1"
    embedding_timeout_seconds: float = 15.0

    def admin_key_set(self) -> set[str]:
        return {k.strip() for k in self.admin_keys.split(",") if k.strip()}

    def caller_key_set(self) -> set[str]:
        return {k.strip() for k in self.caller_keys.split(",") if k.strip()}

    def uses_default_dev_keys(self) -> bool:
        return _DEV_ADMIN_KEY in self.admin_key_set() or _DEV_CALLER_KEY in self.caller_key_set()

    def semantic_enabled(self) -> bool:
        return bool(self.openai_api_key.strip())
