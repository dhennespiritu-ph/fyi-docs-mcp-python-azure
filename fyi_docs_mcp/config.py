"""Configuration management with Pydantic validation."""

import json
import os
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Production FYI External API base URLs by region
REGION_BASE_URLS: dict[str, str] = {
    "uk": "https://api-eu-west-2.fyi.app/external",
    "au": "https://api-ap-southeast-2.fyi.app/external",
    "anz": "https://api-ap-southeast-2.fyi.app/external",
    "ap-southeast-2": "https://api-ap-southeast-2.fyi.app/external",
    "eu-west-2": "https://api-eu-west-2.fyi.app/external",
}


def _load_local_settings() -> dict[str, str]:
    """Load settings from local.settings.json for Azure Functions local development."""
    # Look for local.settings.json in the project root (current working directory)
    current_dir = Path.cwd()
    local_settings_path = current_dir / "local.settings.json"

    if local_settings_path.exists():
        try:
            with open(local_settings_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("Values", {})
        except Exception:
            pass
    return {}


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
        env_prefix="",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type["BaseSettings"],
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        # Priority: init > env vars > local.settings.json > .env file > file secrets
        local_settings = _load_local_settings()
        return (
            init_settings,
            env_settings,
            lambda: local_settings,
            dotenv_settings,
            file_secret_settings,
        )

    # Required — FYI Custom App / integration credentials
    FYI_ACCESS_ID: str = Field(..., min_length=1, description="FYI_ACCESS_ID is required")
    FYI_ACCESS_SECRET: str = Field(..., min_length=1, description="FYI_ACCESS_SECRET is required")
    FYI_REGION: str = Field(default="uk", min_length=1)
    FYI_APPLICATION_ID: str | None = None
    FYI_API_USER: str | None = None
    FYI_BASE_URL: str | None = None

    # Required — shared secret protecting /mcp (Bearer or x-api-key)
    MCP_API_KEY: str = Field(..., min_length=16, description="MCP_API_KEY is required (min 16 chars)")

    # Optional
    PORT: int = Field(default=3000, gt=0)
    NODE_ENV: str | None = None


class AppConfig(BaseModel):
    """Processed application configuration."""
    access_id: str
    access_secret: str
    region: str
    application_id: str | None = None
    api_user: str | None = None
    base_url: str
    mcp_api_key: str
    port: int
    node_env: str = "development"

    @classmethod
    def from_settings(cls, settings: Settings) -> "AppConfig":
        """Create AppConfig from validated settings."""
        region = settings.FYI_REGION.lower()
        base_url = settings.FYI_BASE_URL or REGION_BASE_URLS.get(region)

        if not base_url:
            raise ValueError(
                f'Unknown FYI_REGION "{settings.FYI_REGION}". '
                "Use uk, au/anz, or set FYI_BASE_URL."
            )

        # FYI expects form email=address when acting as a user
        api_user = settings.FYI_API_USER
        if api_user and "=" not in api_user:
            api_user = f"email={api_user}"

        return cls(
            access_id=settings.FYI_ACCESS_ID,
            access_secret=settings.FYI_ACCESS_SECRET,
            region=region,
            application_id=settings.FYI_APPLICATION_ID,
            api_user=api_user,
            base_url=base_url.rstrip("/"),
            mcp_api_key=settings.MCP_API_KEY,
            port=settings.PORT,
            node_env=settings.NODE_ENV or "development",
        )


# Global config instance (loaded on import)
_settings: Settings | None = None
_config: AppConfig | None = None


def load_config(env: dict[str, str] | None = None) -> AppConfig:
    """Load and validate configuration. Fail-fast if required FYI credentials are missing."""
    global _settings, _config

    if _config is not None:
        return _config

    if env is not None:
        # For testing - create settings from provided dict
        _settings = Settings.model_validate(env)
    else:
        _settings = Settings()

    _config = AppConfig.from_settings(_settings)
    return _config


def get_config() -> AppConfig:
    """Get the loaded config, loading if necessary."""
    global _config
    if _config is None:
        return load_config()
    return _config
