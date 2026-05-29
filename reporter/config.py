"""reporter 환경변수 설정."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    # 호출자(orchestrator)와 공유하는 인증 키. 비우면 검사 생략.
    api_key: str = ""


settings = Settings()
