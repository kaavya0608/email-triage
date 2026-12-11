from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables / the .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"

    database_url: str = "postgresql+asyncpg://triage:triage@localhost:5433/triage"

    jwt_secret: str = "change-me"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60

    # Which LLM backend to use: "ollama" (local, default) or "azure_openai" (cloud)
    llm_provider: str = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b"
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_deployment: str = "gpt-4.1-mini"
    azure_openai_api_version: str = "2024-10-21"

    @property
    def llm_model_name(self) -> str:
        if self.llm_provider == "azure_openai":
            return f"azure_openai:{self.azure_openai_deployment}"
        return f"ollama:{self.ollama_model}"

    google_credentials_file: str = "secrets/credentials.json"
    # Cloud only: the contents of token.json, passed as a secret env var
    google_token_json: str = ""
    google_token_file: str = "secrets/token.json"
    gmail_query: str = "is:unread newer_than:7d"
    calendar_id: str = "primary"
    timezone: str = "Asia/Kolkata"


@lru_cache
def get_settings() -> Settings:
    return Settings()
