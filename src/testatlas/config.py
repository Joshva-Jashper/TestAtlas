from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TESTATLAS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_name: str = "TestAtlas"
    environment: Literal["development", "test", "staging", "production"] = "development"
    github_timeout_seconds: float = Field(default=8.0, gt=0, le=30)
    github_total_timeout_seconds: float = Field(default=30.0, gt=0, le=90)
    planning_total_timeout_seconds: float = Field(default=60.0, gt=0, le=180)
    github_user_agent: str = "TestAtlas/0.1.0"
    run_access_token: SecretStr | None = Field(default=None, repr=False, min_length=32)
    artifact_link_secret: SecretStr | None = Field(
        default=None, repr=False, min_length=32, max_length=256
    )
    workspace_owner_id: UUID | None = None
    ai_compatible_endpoints: dict[str, str] = Field(default_factory=dict)
    ai_provider: Literal["openai"] | None = None
    ai_model: str | None = Field(default=None, min_length=1, max_length=100)
    openai_api_key: SecretStr | None = Field(default=None, repr=False)
    tenant_project_ref: str | None = None
    tenant_publishable_key: SecretStr | None = Field(default=None, repr=False)
    tenant_database_host: str | None = None
    tenant_database_password: SecretStr | None = Field(default=None, repr=False)
    tenant_database_ca: Path | None = None
    tenant_plan_creation_enabled: bool = False
    tenant_execution_enabled: bool = False
    tenant_immediate_controls_enabled: bool = False
    tenant_password_recovery_enabled: bool = False
    tenant_oauth_providers: tuple[Literal["github", "google"], ...] = ()

    @field_validator("tenant_oauth_providers")
    @classmethod
    def unique_oauth_providers(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("OAuth providers must be unique.")
        return value

    @model_validator(mode="after")
    def tenant_configuration(self):
        from testatlas.services.tenant_runtime import validate_tenant_settings

        validate_tenant_settings(self)
        return self

    @field_validator("ai_compatible_endpoints")
    @classmethod
    def validate_compatible_endpoints(cls, value):
        from testatlas.ai.byok import provider_registry

        provider_registry(value)
        return value

    @field_validator("ai_model")
    @classmethod
    def strip_ai_model(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("AI model name cannot be blank.")
        return value.strip() if value is not None else None

    @field_validator("openai_api_key")
    @classmethod
    def reject_blank_openai_api_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().strip():
            raise ValueError("OpenAI API key cannot be blank.")
        return value

    @model_validator(mode="after")
    def require_complete_ai_configuration(self) -> Settings:
        configured = (self.ai_provider, self.ai_model, self.openai_api_key)
        if any(value is not None for value in configured) and any(
            value is None for value in configured
        ):
            raise ValueError(
                "AI configuration requires TESTATLAS_AI_PROVIDER, TESTATLAS_AI_MODEL, "
                "and TESTATLAS_OPENAI_API_KEY together."
            )
        if self.artifact_link_secret is not None:
            key = self.artifact_link_secret.get_secret_value()
            if (
                len(key.strip()) < 32
                or self.run_access_token is None
                or key == self.run_access_token.get_secret_value()
            ):
                raise ValueError(
                    "Evidence links require a separate secret and configured run access."
                )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
