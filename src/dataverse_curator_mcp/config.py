"""Settings, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass

HARD_LIMIT = 100


class ConfigError(ValueError):
    """The environment is missing or has an invalid setting."""


@dataclass(frozen=True)
class Settings:
    """How to reach the Dataverse installation and what the assistant may do."""

    url: str
    api_token: str | None = None
    allow_drafts: bool = False
    max_results: int = 20
    timeout: float = 30.0

    @property
    def can_create_drafts(self) -> bool:
        """Drafts need both the opt-in and a token to act as a user."""
        return self.allow_drafts and bool(self.api_token)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ if env is None else env)
        url = env.get("DATAVERSE_URL", "").strip().rstrip("/")
        if not url:
            raise ConfigError(
                "Set DATAVERSE_URL to your Dataverse installation, for example https://demo.dataverse.org"
            )
        if not url.startswith(("https://", "http://")):
            raise ConfigError("DATAVERSE_URL must start with https:// or http://")

        try:
            max_results = int(env.get("DATAVERSE_MAX_RESULTS", "20"))
            timeout = float(env.get("DATAVERSE_TIMEOUT", "30"))
        except ValueError as error:
            raise ConfigError(f"Invalid number in the environment: {error}") from error

        return cls(
            url=url,
            api_token=env.get("DATAVERSE_API_TOKEN", "").strip() or None,
            allow_drafts=env.get("DATAVERSE_ALLOW_DRAFTS", "").strip().lower() in {"1", "true", "yes"},
            max_results=max(1, min(max_results, HARD_LIMIT)),
            timeout=max(1.0, timeout),
        )
