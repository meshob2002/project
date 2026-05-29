"""봇 환경변수 설정."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    discord_token: str = ""
    # 슬래시 커맨드를 즉시 등록할 서버 ID. 비우면 글로벌 등록(반영에 시간이 걸림).
    discord_guild_id: int | None = None
    # 이 사용자만 명령을 쓸 수 있다(본인 전용).
    allowed_user_id: int | None = None
    # analyzer 컨테이너 주소 (docker 네트워크 내부).
    analyzer_url: str = "http://analyzer:8000"
    # analyzer 와 공유하는 인증 키(X-API-Key). 비우면 헤더 미전송.
    api_key: str = ""
    # analyzer 호출 타임아웃(초).
    request_timeout: int = 300


settings = Settings()
