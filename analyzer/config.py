"""환경변수 기반 설정."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    # bot <-> analyzer 사이 공유 키. 비어 있으면 인증 검사를 건너뛴다(로컬 테스트용).
    api_key: str = ""
    workspace_dir: str = "/tmp/analyzer-workspace"
    max_upload_mb: int = 25


settings = Settings()
