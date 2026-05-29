"""리포트 에이전트.

입력: analyzer 의 분석 결과(answer 텍스트 + 구조화된 datasets).
처리:
  1) Gemini 로 리포트 서술(제목/요약/차트별 코멘트)을 구조화 출력으로 생성(실패 시 폴백).
  2) datasets 를 ECharts option 으로 변환하고, 서술과 함께 단일 HTML 로 렌더링.
출력: ECharts(CDN)를 포함한 self-contained HTML 문자열.
"""

from __future__ import annotations

import html
import json

from google import genai
from google.genai import types
from pydantic import BaseModel

from echarts import build_option

ECHARTS_CDN = "https://cdn.jsdelivr.net/npm/echarts@5.5.1/dist/echarts.min.js"


class ReportContent(BaseModel):
    title: str
    summary: str
    chart_comments: list[str]  # datasets 순서에 맞춘 코멘트


class ReportAgent:
    def __init__(self, api_key: str, model: str = "gemini-2.5-flash"):
        self._api_key = api_key
        self._model = model
        self._client_obj: genai.Client | None = None

    @property
    def _client(self) -> genai.Client:
        if self._client_obj is None:
            if not self._api_key:
                raise RuntimeError("GEMINI_API_KEY 가 설정되지 않았습니다.")
            self._client_obj = genai.Client(api_key=self._api_key)
        return self._client_obj

    def _narrate(self, answer: str, datasets: list[dict]) -> ReportContent:
        """LLM 으로 리포트 서술 생성. 키 없거나 실패하면 폴백."""
        n = len(datasets)
        try:
            ds_summary = "\n".join(
                f"- {d.get('name', '?')} ({d.get('chart_type', '?')}): "
                f"categories={d.get('categories', [])[:8]}"
                for d in datasets
            )
            prompt = (
                "다음은 데이터 분석 결과다. 한국어로 간결한 리포트를 작성하라.\n"
                f"[분석 요약]\n{answer}\n\n[차트 데이터 {n}개]\n{ds_summary}\n\n"
                f"chart_comments 는 정확히 {n}개여야 하며 각 차트를 1~2문장으로 설명한다."
            )
            resp = self._client.models.generate_content(
                model=self._model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=ReportContent,
                    temperature=0.3,
                ),
            )
            content: ReportContent = resp.parsed  # type: ignore[assignment]
            if content is None:
                raise ValueError("empty parse")
            # 코멘트 개수 보정
            comments = list(content.chart_comments)
            comments += [""] * (n - len(comments))
            content.chart_comments = comments[:n]
            return content
        except Exception:
            return ReportContent(
                title="데이터 분석 리포트",
                summary=answer or "(요약 없음)",
                chart_comments=[str(d.get("name", "")) for d in datasets],
            )

    def build_html(self, answer: str, datasets: list[dict]) -> str:
        charts = _group_datasets(datasets)  # chart_group 으로 다중 시리즈 병합
        content = self._narrate(answer, charts)
        charts_html = []
        for i, ds in enumerate(charts):
            option = build_option(ds)
            comment = content.chart_comments[i] if i < len(content.chart_comments) else ""
            charts_html.append(_chart_block(i, option, comment, ds))
        return _render_page(content.title, content.summary, charts_html)


def _group_datasets(datasets: list[dict]) -> list[dict]:
    """chart_group 이 같은 데이터셋의 series 를 한 차트로 병합한다."""
    groups: dict[str, dict] = {}
    ordered: list[dict] = []
    for ds in datasets:
        key = ds.get("chart_group")
        if not key:
            ordered.append(ds)
            continue
        if key not in groups:
            merged = {
                "name": ds.get("name", "차트"),
                "chart_type": ds.get("chart_type", "bar"),
                "categories": list(ds.get("categories", [])),
                "series": [],
            }
            groups[key] = merged
            ordered.append(merged)
        groups[key]["series"].extend(ds.get("series", []))
    return ordered


def _chart_block(idx: int, option: dict, comment: str, dataset: dict) -> str:
    cid = f"chart_{idx}"
    option_json = json.dumps(option, ensure_ascii=False)
    comment_html = f'<p class="comment">{html.escape(comment)}</p>' if comment else ""
    return f"""
    <section class="card">
      <div id="{cid}" class="chart"></div>
      {comment_html}
      {_data_table(dataset)}
    </section>
    <script>
      (function() {{
        var el = document.getElementById("{cid}");
        var chart = echarts.init(el);
        chart.setOption({option_json});
        window.addEventListener("resize", function() {{ chart.resize(); }});
      }})();
    </script>"""


def _data_table(dataset: dict) -> str:
    """차트 아래에 원본 데이터 표를 함께 보여준다(투명성)."""
    categories = [str(c) for c in dataset.get("categories", [])]
    series = dataset.get("series", []) or []
    if not categories or not series:
        return ""
    head = "".join(f"<th>{html.escape(str(s.get('name', '')))}</th>" for s in series)
    rows = []
    for i, cat in enumerate(categories):
        cells = "".join(
            f"<td>{_fmt(s.get('data', [])[i]) if i < len(s.get('data', [])) else ''}</td>"
            for s in series
        )
        rows.append(f"<tr><th>{html.escape(cat)}</th>{cells}</tr>")
    return (
        '<details class="data"><summary>데이터 보기</summary>'
        f"<table><thead><tr><th></th>{head}</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></details>"
    )


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.4g}"
    return html.escape(str(v))


def _render_page(title: str, summary: str, charts_html: list[str]) -> str:
    safe_title = html.escape(title)
    safe_summary = html.escape(summary).replace("\n", "<br>")
    charts = "\n".join(charts_html) if charts_html else '<p class="comment">표시할 차트가 없습니다.</p>'
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{safe_title}</title>
  <script src="{ECHARTS_CDN}"></script>
  <style>
    body {{ font-family: -apple-system, "Segoe UI", Roboto, "Noto Sans KR", sans-serif;
            margin: 0; background: #f5f6f8; color: #222; }}
    .wrap {{ max-width: 960px; margin: 0 auto; padding: 24px; }}
    h1 {{ font-size: 1.6rem; }}
    .summary {{ background: #fff; border-radius: 10px; padding: 16px 20px;
                box-shadow: 0 1px 3px rgba(0,0,0,.08); line-height: 1.6; }}
    .card {{ background: #fff; border-radius: 10px; padding: 16px; margin-top: 20px;
             box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
    .chart {{ width: 100%; height: 380px; }}
    .comment {{ color: #555; margin: 8px 4px 0; line-height: 1.5; }}
    .data {{ margin-top: 10px; }}
    .data summary {{ cursor: pointer; color: #2563eb; font-size: .9rem; }}
    table {{ border-collapse: collapse; margin-top: 8px; font-size: .85rem; width: 100%; }}
    th, td {{ border: 1px solid #e5e7eb; padding: 4px 8px; text-align: right; }}
    thead th {{ background: #f9fafb; }}
    footer {{ color: #999; font-size: .8rem; text-align: center; margin: 28px 0; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>{safe_title}</h1>
    <div class="summary">{safe_summary}</div>
    {charts}
    <footer>Generated by Data Analysis Agent · ECharts</footer>
  </div>
</body>
</html>"""
