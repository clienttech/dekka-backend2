from functools import lru_cache

from pydantic import Field, AliasChoices, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Dekka Booking API"
    environment: str = Field(
        default="development",
        validation_alias=AliasChoices("APP_ENV", "ENVIRONMENT"),
    )
    port: int = 8000
    database_url: str = "sqlite:///./data/app.db"
    secret_key: str = Field(
        default="unsafe-development-secret-change-me",
        validation_alias=AliasChoices("JWT_SECRET", "SECRET_KEY"),
    )
    access_token_minutes: int = 30
    refresh_token_days: int = 30
    media_dir: str = "media"
    upload_max_bytes: int = 10 * 1024 * 1024
    frontend_origins: str = Field(
        default="http://localhost:3000,http://localhost:5173",
        validation_alias=AliasChoices("CORS_ORIGINS", "FRONTEND_ORIGINS"),
    )
    auto_migrate: bool = True
    scheduler_enabled: bool = True
    seed_demo: bool = False
    admin_phone: str = "+201000000000"
    admin_password: str = "ChangeMe123!"
    seed_admin_email: str = "admin@dekka.com"

    @model_validator(mode="after")
    def secure_production_settings(self):
        if self.environment.lower() == "production":
            if len(self.secret_key) < 32 or self.secret_key == "unsafe-development-secret-change-me":
                raise ValueError("Production requires a unique JWT_SECRET of at least 32 characters")
            if self.admin_password == "ChangeMe123!":
                raise ValueError("Production requires a unique ADMIN_PASSWORD")
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.frontend_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
