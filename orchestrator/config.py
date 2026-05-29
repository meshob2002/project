"""orchestrator 환경변수 설정."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    analyzer_url: str = "http://analyzer:8000"
    reporter_url: str = "http://reporter:8000"
    # 다운스트림(analyzer/reporter)·업스트림(bot)이 공유하는 인증 키.
    api_key: str = ""
    request_timeout: int = 300


settings = Settings()
