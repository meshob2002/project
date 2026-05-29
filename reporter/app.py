"""reporter REST API.

POST /report : 분석 결과(answer + datasets)를 받아 ECharts HTML 을 반환.
GET  /health : 헬스체크.
"""

from __future__ import annotations

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from config import settings
from report import ReportAgent

app = FastAPI(title="ECharts Report Agent", version="0.1.0")
_agent = ReportAgent(api_key=settings.gemini_api_key, model=settings.gemini_model)


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    if settings.api_key and x_api_key != settings.api_key:
        raise HTTPException(status_code=401, detail="invalid or missing X-API-Key")


class ReportRequest(BaseModel):
    answer: str = ""
    datasets: list[dict] = []


class ReportResponse(BaseModel):
    html: str


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/report", response_model=ReportResponse, dependencies=[Depends(require_api_key)])
def report(req: ReportRequest) -> ReportResponse:
    html_doc = _agent.build_html(answer=req.answer, datasets=req.datasets)
    return ReportResponse(html=html_doc)
