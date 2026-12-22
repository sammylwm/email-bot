from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from bot.settings.app import AppConfig
from bot.settings.database import DatabaseConfig

CURRENT_DIR = Path(__file__).resolve().parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(CURRENT_DIR / "template.env", CURRENT_DIR / ".env"),
        env_prefix="APP__",
        env_nested_delimiter="__",
        hide_input_in_errors=True,
    )

    app: AppConfig = AppConfig()
    database: DatabaseConfig = DatabaseConfig()


settings = Settings()
