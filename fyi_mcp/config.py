"""Configuration for FYI Docs MCP Server."""
import os
from pydantic_settings import BaseSettings
from pydantic import Field
from typing import Optional


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # FYI API Credentials (required)
    fyi_access_id: str = Field(..., validation_alias="FYI_ACCESS_ID")
    fyi_access_secret: str = Field(..., validation_alias="FYI_ACCESS_SECRET")

    # FYI Region (optional, defaults to uk)
    fyi_region: str = Field(default="uk", validation_alias="FYI_REGION")

    # Optional FYI headers
    fyi_application_id: Optional[str] = Field(default=None, validation_alias="FYI_APPLICATION_ID")
    fyi_api_user: Optional[str] = Field(default=None, validation_alias="FYI_API_USER")
    fyi_base_url: Optional[str] = Field(default=None, validation_alias="FYI_BASE_URL")

    # MCP API Key (required, min 16 chars)
    mcp_api_key: str = Field(..., validation_alias="MCP_API_KEY", min_length=16)

    # Server settings
    port: int = Field(default=3000, validation_alias="PORT")
    node_env: str = Field(default="development", validation_alias="NODE_ENV")

    # Azure Functions specific
    azure_webjobs_storage: Optional[str] = Field(default=None, validation_alias="AzureWebJobsStorage")

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        extra = "ignore"


# Production FYI External API base URLs by region
REGION_BASE_URLS: dict[str, str] = {
    "uk": "https://api-eu-west-2.fyi.app/external",
    "au": "https://api-ap-southeast-2.fyi.app/external",
    "anz": "https://api-ap-southeast-2.fyi.app/external",
    "ap-southeast-2": "https://api-ap-southeast-2.fyi.app/external",
    "eu-west-2": "https://api-eu-west-2.fyi.app/external",
}


def load_config() -> Settings:
    """Load and validate configuration. Fail-fast if required credentials are missing."""
    settings = Settings()

    # Validate and set base URL
    region = settings.fyi_region.lower()
    if settings.fyi_base_url:
        base_url = settings.fyi_base_url.rstrip("/")
    elif region in REGION_BASE_URLS:
        base_url = REGION_BASE_URLS[region].rstrip("/")
    else:
        raise ValueError(
            f'Unknown FYI_REGION "{settings.fyi_region}". Use uk, au/anz, or set FYI_BASE_URL.'
        )

    # Store base_url on settings for easy access
    settings._base_url = base_url  # type: ignore
    return settings


# Load config once at module import
config = load_config()


def get_base_url() -> str:
    """Get the FYI API base URL."""
    return config._base_url  # type: ignore


def get_region() -> str:
    """Get the FYI region."""
    return config.fyi_region


def get_headers() -> dict[str, str]:
    """Get the standard FYI API headers."""
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "x-fyi-access-id": config.fyi_access_id,
        "x-fyi-access-secret": config.fyi_access_secret,
    }

    if config.fyi_application_id:
        headers["x-fyi-application-id"] = config.fyi_application_id

    if config.fyi_api_user:
        if "=" in config.fyi_api_user:
            headers["x-api-user"] = config.fyi_api_user
        else:
            headers["x-api-user"] = f"email={config.fyi_api_user}"

    return headers