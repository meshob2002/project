"""analyzer REST API (FastAPI).

POST /analyze  : 파일(CSV/Excel) + 프롬프트로 새 세션 분석, 또는 session_id 로 후속 분석.
GET  /health   : 헬스체크.

인증: API_KEY 환경변수가 설정된 경우 X-API-Key 헤더로 검증(본인만 사용).
멀티턴: 첫 요청은 file 필수(세션 생성), 이후 요청은 session_id 로 같은 커널/대화를 이어감.
"""

from __future__ import annotations

import os
import shutil

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from agent import AnalysisAgent
from config import settings
from kernel import JupyterKernel, png_to_data_uri
from profiler import profile_file
from session import SessionManager

ALLOWED_EXT = {".csv", ".xlsx", ".xls"}

app = FastAPI(title="Data Analysis Agent", version="0.2.0")
_agent = AnalysisAgent(api_key=settings.gemini_api_key, model=settings.gemini_model)
_sessions = SessionManager(ttl_seconds=settings.session_ttl, max_sessions=settings.max_sessions)


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """API_KEY 가 설정돼 있으면 헤더를 검증한다."""
    if settings.api_key and x_api_key != settings.api_key:
        raise HTTPException(status_code=401, detail="invalid or missing X-API-Key")


class StepOut(BaseModel):
    code: str
    output: str


class AnalyzeResponse(BaseModel):
    session_id: str
    answer: str
    steps: list[StepOut]
    images: list[str]  # data URI (base64 PNG)
    datasets: list[dict]  # emit_dataset 로 등록된 차트 데이터


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/analyze", response_model=AnalyzeResponse, dependencies=[Depends(require_api_key)])
async def analyze(
    prompt: str = Form(...),
    session_id: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
) -> AnalyzeResponse:
    session = _sessions.get(session_id)

    if session is None:
        # 새 세션: 파일 필요
        if file is None:
            raise HTTPException(status_code=400, detail="새 분석에는 파일이 필요합니다.")
        session, user_message = await _new_session(file, prompt)
    else:
        # 후속 턴: 같은 커널/대화를 이어감 (파일은 무시)
        user_message = prompt

    result = await run_in_threadpool(
        _agent.run,
        session.kernel,
        session.filename,
        user_message,
        session.contents,
    )

    return AnalyzeResponse(
        session_id=session.id,
        answer=result.answer,
        steps=[StepOut(code=s.code, output=s.output) for s in result.steps],
        images=[png_to_data_uri(img) for img in result.images],
        datasets=result.datasets,
    )


async def _new_session(file: UploadFile, prompt: str):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(
            status_code=400,
            detail=f"지원하지 않는 형식입니다: '{ext}'. 허용: {sorted(ALLOWED_EXT)}",
        )

    workdir = os.path.join(settings.workspace_dir, os.urandom(6).hex())
    os.makedirs(workdir, exist_ok=True)
    safe_name = f"data{ext}"
    dest = os.path.join(workdir, safe_name)
    try:
        with open(dest, "wb") as f:
            shutil.copyfileobj(file.file, f)

        size_mb = os.path.getsize(dest) / (1024 * 1024)
        if size_mb > settings.max_upload_mb:
            raise HTTPException(
                status_code=413,
                detail=f"파일이 너무 큽니다({size_mb:.1f}MB > {settings.max_upload_mb}MB).",
            )

        profile = await run_in_threadpool(profile_file, dest)
        kernel = await run_in_threadpool(JupyterKernel, workdir)
        session = _sessions.create(kernel=kernel, workdir=workdir, filename=safe_name)
        user_message = (
            f"{profile}\n\n위는 업로드된 파일 `{safe_name}` 의 구조다.\n\n사용자 요청: {prompt}"
        )
        return session, user_message
    except HTTPException:
        shutil.rmtree(workdir, ignore_errors=True)
        raise
    except Exception:
        shutil.rmtree(workdir, ignore_errors=True)
        raise
