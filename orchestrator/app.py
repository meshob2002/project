"""orchestrator REST API.

분석 → 리포트 파이프라인을 조율한다.
POST /run    : 파일(CSV/Excel) + 프롬프트 → analyzer 분석 → reporter HTML → 결합 결과.
GET  /health : 헬스체크.
"""

from __future__ import annotations

import httpx
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel

from config import settings

app = FastAPI(title="Analysis Orchestrator", version="0.1.0")


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    if settings.api_key and x_api_key != settings.api_key:
        raise HTTPException(status_code=401, detail="invalid or missing X-API-Key")


def _downstream_headers() -> dict[str, str]:
    return {"X-API-Key": settings.api_key} if settings.api_key else {}


class RunResponse(BaseModel):
    session_id: str
    answer: str
    html: str
    datasets: list[dict]
    images: list[str]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/run", response_model=RunResponse, dependencies=[Depends(require_api_key)])
async def run(
    prompt: str = Form(...),
    session_id: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
) -> RunResponse:
    headers = _downstream_headers()
    timeout = httpx.Timeout(settings.request_timeout)

    form: dict[str, str] = {"prompt": prompt}
    if session_id:
        form["session_id"] = session_id
    files = None
    if file is not None:
        data = await file.read()
        files = {"file": (file.filename, data, file.content_type or "application/octet-stream")}

    async with httpx.AsyncClient(timeout=timeout) as client:
        # 1) 분석
        try:
            r = await client.post(
                f"{settings.analyzer_url}/analyze",
                data=form,
                files=files,
                headers=headers,
            )
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"analyzer 연결 실패: {e}")
        if r.status_code != 200:
            raise HTTPException(status_code=502, detail=f"analyzer {r.status_code}: {r.text[:300]}")
        analysis = r.json()

        # 2) 리포트(HTML)
        try:
            rr = await client.post(
                f"{settings.reporter_url}/report",
                json={"answer": analysis.get("answer", ""), "datasets": analysis.get("datasets", [])},
                headers=headers,
            )
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"reporter 연결 실패: {e}")
        if rr.status_code != 200:
            raise HTTPException(status_code=502, detail=f"reporter {rr.status_code}: {rr.text[:300]}")
        html_doc = rr.json().get("html", "")

    return RunResponse(
        session_id=analysis.get("session_id", ""),
        answer=analysis.get("answer", ""),
        html=html_doc,
        datasets=analysis.get("datasets", []),
        images=analysis.get("images", []),
    )
