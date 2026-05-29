"""analyzer REST API (FastAPI).

POST /analyze  : 파일(CSV/Excel) + 프롬프트를 받아 분석 결과를 반환.
GET  /health   : 헬스체크.

인증: API_KEY 환경변수가 설정된 경우 X-API-Key 헤더로 검증(본인만 사용).
"""

from __future__ import annotations

import os
import shutil
import uuid

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel

from agent import AnalysisAgent
from config import settings
from kernel import JupyterKernel, png_to_data_uri

ALLOWED_EXT = {".csv", ".xlsx", ".xls"}

app = FastAPI(title="Data Analysis Agent", version="0.1.0")
_agent = AnalysisAgent(api_key=settings.gemini_api_key, model=settings.gemini_model)


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """API_KEY 가 설정돼 있으면 헤더를 검증한다."""
    if settings.api_key and x_api_key != settings.api_key:
        raise HTTPException(status_code=401, detail="invalid or missing X-API-Key")


class StepOut(BaseModel):
    code: str
    output: str


class AnalyzeResponse(BaseModel):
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
    file: UploadFile = File(...),
) -> AnalyzeResponse:
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(
            status_code=400,
            detail=f"지원하지 않는 형식입니다: '{ext}'. 허용: {sorted(ALLOWED_EXT)}",
        )

    # 세션별 격리된 작업 디렉토리
    session_id = uuid.uuid4().hex[:12]
    workdir = os.path.join(settings.workspace_dir, session_id)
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

        kernel = JupyterKernel(workdir=workdir)
        try:
            result = _agent.run(kernel=kernel, filename=safe_name, prompt=prompt)
        finally:
            kernel.shutdown()

        return AnalyzeResponse(
            answer=result.answer,
            steps=[StepOut(code=s.code, output=s.output) for s in result.steps],
            images=[png_to_data_uri(img) for img in result.images],
            datasets=result.datasets,
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
