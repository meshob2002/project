"""emit_dataset 로 등록된 데이터셋을 ECharts option(dict) 으로 변환.

데이터셋 형식 (analyzer 의 emit_dataset 과 동일):
    {
      "name": "지역별 평균 매출",
      "chart_type": "bar" | "line" | "pie",
      "categories": ["A", "B", ...],
      "series": [{"name": "sales", "data": [170, 156.7, ...]}, ...]
    }
"""

from __future__ import annotations


def build_option(dataset: dict) -> dict:
    """단일 데이터셋 -> ECharts option dict. 알 수 없는 타입은 bar 로 처리."""
    title = str(dataset.get("name", "차트"))
    chart_type = str(dataset.get("chart_type", "bar")).lower()
    categories = [str(c) for c in dataset.get("categories", [])]
    series = dataset.get("series", []) or []

    if chart_type == "pie":
        return _pie_option(title, categories, series)
    if chart_type not in ("bar", "line"):
        chart_type = "bar"
    return _cartesian_option(title, chart_type, categories, series)


def _cartesian_option(title: str, chart_type: str, categories: list[str], series: list[dict]) -> dict:
    return {
        "title": {"text": title, "left": "center"},
        "tooltip": {"trigger": "axis"},
        "legend": {"top": "bottom"},
        "xAxis": {"type": "category", "data": categories},
        "yAxis": {"type": "value"},
        "series": [
            {
                "name": str(s.get("name", f"series{i+1}")),
                "type": chart_type,
                "data": list(s.get("data", [])),
                "smooth": chart_type == "line",
            }
            for i, s in enumerate(series)
        ],
    }


def _pie_option(title: str, categories: list[str], series: list[dict]) -> dict:
    data = series[0].get("data", []) if series else []
    pie_data = [
        {"name": categories[i] if i < len(categories) else f"item{i+1}", "value": v}
        for i, v in enumerate(data)
    ]
    return {
        "title": {"text": title, "left": "center"},
        "tooltip": {"trigger": "item"},
        "legend": {"top": "bottom"},
        "series": [
            {
                "name": title,
                "type": "pie",
                "radius": "55%",
                "data": pie_data,
                "emphasis": {
                    "itemStyle": {
                        "shadowBlur": 10,
                        "shadowOffsetX": 0,
                        "shadowColor": "rgba(0, 0, 0, 0.5)",
                    }
                },
            }
        ],
    }
