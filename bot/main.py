"""Discord 봇: CSV/Excel 분석 + ECharts 리포트.

명령:
  /analyze prompt file [preview]  : 새 분석 세션 시작(파일 업로드).
  /followup prompt [preview]      : 같은 채널의 진행 중 세션에 후속 질문(멀티턴).

흐름: 본인(ALLOWED_USER_ID)만 허용 → defer() → orchestrator /run 호출 →
요약 + report.html 첨부. 채널별 session_id 를 기억해 멀티턴을 잇는다.
"""

from __future__ import annotations

import base64
import io
import logging

import aiohttp
import discord
from discord import app_commands

from config import settings

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bot")

ALLOWED_EXT = (".csv", ".xlsx", ".xls")
# Discord 메시지 본문 한도(2000)보다 약간 보수적으로.
MAX_MSG = 1900


class AnalyzerBot(discord.Client):
    def __init__(self) -> None:
        # 슬래시 커맨드만 사용하므로 특별한 intent 불필요.
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)
        # 채널 ID -> analyzer 세션 ID (멀티턴 연결, 봇 재시작 시 초기화)
        self.sessions: dict[int, str] = {}

    async def setup_hook(self) -> None:
        if settings.discord_guild_id:
            guild = discord.Object(id=settings.discord_guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            log.info("slash commands synced to guild %s", settings.discord_guild_id)
        else:
            await self.tree.sync()
            log.info("slash commands synced globally")


client = AnalyzerBot()


@client.event
async def on_ready() -> None:
    log.info("logged in as %s (id=%s)", client.user, client.user and client.user.id)


def _is_allowed(user_id: int) -> bool:
    return settings.allowed_user_id is None or user_id == settings.allowed_user_id


async def _call_backend(
    prompt: str,
    *,
    filename: str | None = None,
    data: bytes | None = None,
    session_id: str | None = None,
) -> dict:
    """orchestrator /run 호출 (분석 + 리포트). 파일/세션은 선택."""
    form = aiohttp.FormData()
    form.add_field("prompt", prompt)
    if session_id:
        form.add_field("session_id", session_id)
    if data is not None and filename:
        form.add_field("file", data, filename=filename, content_type="application/octet-stream")
    headers = {"X-API-Key": settings.api_key} if settings.api_key else {}
    timeout = aiohttp.ClientTimeout(total=settings.request_timeout)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            f"{settings.backend_url}/run", data=form, headers=headers
        ) as resp:
            body = await resp.json()
            if resp.status != 200:
                detail = body.get("detail", body) if isinstance(body, dict) else body
                raise RuntimeError(f"backend {resp.status}: {detail}")
            return body


def _decode_images(images: list[str]) -> list[discord.File]:
    """data URI(base64 PNG) 목록을 discord.File 로 변환."""
    files: list[discord.File] = []
    for i, uri in enumerate(images, 1):
        b64 = uri.split(",", 1)[-1]
        try:
            raw = base64.b64decode(b64)
        except Exception:
            continue
        files.append(discord.File(io.BytesIO(raw), filename=f"chart_{i}.png"))
    return files


async def _send_result(interaction: discord.Interaction, result: dict, preview: bool) -> None:
    answer = (result.get("answer") or "").strip() or "(결과가 비어 있습니다.)"
    if len(answer) > MAX_MSG:
        answer = answer[:MAX_MSG] + "\n…(생략됨)"

    files: list[discord.File] = []
    html_doc = result.get("html") or ""
    if html_doc:
        files.append(discord.File(io.BytesIO(html_doc.encode("utf-8")), filename="report.html"))
    if preview:
        files.extend(_decode_images(result.get("images", []))[:9])

    await interaction.followup.send(content=answer, files=files)


@client.tree.command(name="analyze", description="CSV/Excel 파일을 업로드하면 요청에 맞게 분석합니다.")
@app_commands.describe(
    prompt="분석 요청 (예: 지역별 평균 매출을 구하고 추세를 그려줘)",
    file="분석할 CSV 또는 Excel 파일",
    preview="정적 차트 이미지(matplotlib) 미리보기도 함께 첨부할지 여부",
)
async def analyze(
    interaction: discord.Interaction,
    prompt: str,
    file: discord.Attachment,
    preview: bool = False,
) -> None:
    if not _is_allowed(interaction.user.id):
        await interaction.response.send_message("이 봇은 소유자만 사용할 수 있습니다.", ephemeral=True)
        return

    if not (file.filename or "").lower().endswith(ALLOWED_EXT):
        await interaction.response.send_message(
            f"지원하지 않는 형식입니다. 허용: {', '.join(ALLOWED_EXT)}", ephemeral=True
        )
        return

    await interaction.response.defer(thinking=True)
    try:
        data = await file.read()
        result = await _call_backend(prompt, filename=file.filename, data=data)
    except Exception as e:  # noqa: BLE001
        log.exception("analyze failed")
        await interaction.followup.send(f"⚠️ 분석 중 오류가 발생했습니다:\n```\n{str(e)[:1500]}\n```")
        return

    # 새 세션 ID 를 채널에 기록 → 이후 /followup 으로 이어감.
    if result.get("session_id") and interaction.channel_id:
        client.sessions[interaction.channel_id] = result["session_id"]

    await _send_result(interaction, result, preview)


@client.tree.command(name="followup", description="진행 중인 분석에 후속 질문을 합니다(같은 채널).")
@app_commands.describe(
    prompt="후속 요청 (예: B지역만 따로 다시 그려줘)",
    preview="정적 차트 이미지(matplotlib) 미리보기도 함께 첨부할지 여부",
)
async def followup(
    interaction: discord.Interaction,
    prompt: str,
    preview: bool = False,
) -> None:
    if not _is_allowed(interaction.user.id):
        await interaction.response.send_message("이 봇은 소유자만 사용할 수 있습니다.", ephemeral=True)
        return

    session_id = client.sessions.get(interaction.channel_id or -1)
    if not session_id:
        await interaction.response.send_message(
            "이 채널에 진행 중인 분석이 없습니다. 먼저 `/analyze` 로 시작하세요.", ephemeral=True
        )
        return

    await interaction.response.defer(thinking=True)
    try:
        result = await _call_backend(prompt, session_id=session_id)
    except Exception as e:  # noqa: BLE001
        log.exception("followup failed")
        await interaction.followup.send(f"⚠️ 후속 분석 중 오류가 발생했습니다:\n```\n{str(e)[:1500]}\n```")
        return

    await _send_result(interaction, result, preview)


def main() -> None:
    if not settings.discord_token:
        raise SystemExit("DISCORD_TOKEN 이 설정되지 않았습니다.")
    client.run(settings.discord_token)


if __name__ == "__main__":
    main()
