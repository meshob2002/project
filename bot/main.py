"""Discord 봇: /analyze 슬래시 커맨드로 CSV/Excel 파일을 분석한다.

흐름:
  1) 본인(ALLOWED_USER_ID)만 허용
  2) 첨부 파일 확장자 검증(.csv/.xlsx/.xls)
  3) defer() 후 analyzer REST(/analyze) 호출 (분석은 수초+ 걸릴 수 있음)
  4) 결과 요약 + 차트 이미지를 follow-up 으로 전송 (verbose 면 코드 단계도)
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

    async def setup_hook(self) -> None:
        # 길드 ID 가 있으면 해당 서버에 즉시 등록, 없으면 글로벌 등록.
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
    # ALLOWED_USER_ID 미설정 시(로컬 테스트) 모두 허용.
    return settings.allowed_user_id is None or user_id == settings.allowed_user_id


async def _call_analyzer(filename: str, data: bytes, prompt: str) -> dict:
    """analyzer /analyze 엔드포인트를 multipart 로 호출."""
    form = aiohttp.FormData()
    form.add_field("prompt", prompt)
    form.add_field("file", data, filename=filename, content_type="application/octet-stream")
    headers = {"X-API-Key": settings.api_key} if settings.api_key else {}
    timeout = aiohttp.ClientTimeout(total=settings.request_timeout)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            f"{settings.analyzer_url}/analyze", data=form, headers=headers
        ) as resp:
            body = await resp.json()
            if resp.status != 200:
                detail = body.get("detail", body) if isinstance(body, dict) else body
                raise RuntimeError(f"analyzer {resp.status}: {detail}")
            return body


def _decode_images(images: list[str]) -> list[discord.File]:
    """data URI(base64 PNG) 목록을 discord.File 로 변환."""
    files: list[discord.File] = []
    for i, uri in enumerate(images, 1):
        b64 = uri.split(",", 1)[-1]  # "data:image/png;base64," 접두 제거
        try:
            raw = base64.b64decode(b64)
        except Exception:
            continue
        files.append(discord.File(io.BytesIO(raw), filename=f"chart_{i}.png"))
    return files


def _format_steps(steps: list[dict]) -> str:
    """코드 단계를 코드블록 텍스트로 묶는다(길이 제한 고려)."""
    chunks = []
    for i, s in enumerate(steps, 1):
        chunks.append(f"**step {i}**\n```python\n{s.get('code', '').strip()}\n```")
    text = "\n".join(chunks)
    return text[:MAX_MSG]


@client.tree.command(name="analyze", description="CSV/Excel 파일을 업로드하면 요청에 맞게 분석합니다.")
@app_commands.describe(
    prompt="분석 요청 (예: 지역별 평균 매출을 구하고 추세를 그려줘)",
    file="분석할 CSV 또는 Excel 파일",
    verbose="생성된 분석 코드 단계까지 함께 보여줄지 여부",
)
async def analyze(
    interaction: discord.Interaction,
    prompt: str,
    file: discord.Attachment,
    verbose: bool = False,
) -> None:
    if not _is_allowed(interaction.user.id):
        await interaction.response.send_message(
            "이 봇은 소유자만 사용할 수 있습니다.", ephemeral=True
        )
        return

    fname = (file.filename or "").lower()
    if not fname.endswith(ALLOWED_EXT):
        await interaction.response.send_message(
            f"지원하지 않는 형식입니다. 허용: {', '.join(ALLOWED_EXT)}", ephemeral=True
        )
        return

    # 분석은 오래 걸릴 수 있으므로 먼저 defer (3초 내 ack 필요).
    await interaction.response.defer(thinking=True)

    try:
        data = await file.read()
        result = await _call_analyzer(file.filename, data, prompt)
    except Exception as e:  # noqa: BLE001 - 사용자에게 에러를 전달
        log.exception("analyze failed")
        await interaction.followup.send(f"⚠️ 분석 중 오류가 발생했습니다:\n```\n{str(e)[:1500]}\n```")
        return

    answer = (result.get("answer") or "").strip() or "(결과가 비어 있습니다.)"
    images = _decode_images(result.get("images", []))
    files = images[:10]  # Discord 첨부 한도

    if len(answer) > MAX_MSG:
        answer = answer[:MAX_MSG] + "\n…(생략됨)"

    await interaction.followup.send(content=answer, files=files)

    if verbose and result.get("steps"):
        await interaction.followup.send(content=_format_steps(result["steps"]))


def main() -> None:
    if not settings.discord_token:
        raise SystemExit("DISCORD_TOKEN 이 설정되지 않았습니다.")
    client.run(settings.discord_token)


if __name__ == "__main__":
    main()
