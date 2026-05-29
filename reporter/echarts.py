"""데이터셋을 ECharts option(dict) 으로 변환.

데이터셋 형식 (analyzer 의 emit_dataset → _to_dataset 결과, reporter 에서 그룹 병합 후):
    {
      "name": "지역별 평균 매출",
      "chart_type": "bar" | "line" | "area" | "pie" | "scatter",
      "categories": ["A", "B", ...],
      "series": [{"name": "sales", "data": [170, 156.7, ...]}, ...]
    }
"""

from __future__ import annotations

CARTESIAN = {"bar", "line", "area"}


def build_option(dataset: dict) -> dict:
    title = str(dataset.get("name", "차트"))
    chart_type = str(dataset.get("chart_type", "bar")).lower()
    categories = [str(c) for c in dataset.get("categories", [])]
    series = dataset.get("series", []) or []

    if chart_type == "pie":
        return _pie_option(title, categories, series)
    if chart_type == "scatter":
        return _scatter_option(title, categories, series)
    if chart_type not in CARTESIAN:
        chart_type = "bar"
    return _cartesian_option(title, chart_type, categories, series)


def _cartesian_option(title: str, chart_type: str, categories: list[str], series: list[dict]) -> dict:
    is_area = chart_type == "area"
    base_type = "line" if is_area else chart_type
    return {
        "title": {"text": title, "left": "center"},
        "tooltip": {"trigger": "axis"},
        "legend": {"top": "bottom"},
        "xAxis": {"type": "category", "data": categories},
        "yAxis": {"type": "value"},
        "series": [
            {
                "name": str(s.get("name", f"series{i+1}")),
                "type": base_type,
                "data": list(s.get("data", [])),
                "smooth": base_type == "line",
                **({"areaStyle": {}} if is_area else {}),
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


def _scatter_option(title: str, categories: list[str], series: list[dict]) -> dict:
    """categories 를 x(숫자), 각 series 의 data 를 y 로 보고 산점도를 만든다."""
    xs = [_to_float(c, i) for i, c in enumerate(categories)]
    return {
        "title": {"text": title, "left": "center"},
        "tooltip": {"trigger": "item"},
        "legend": {"top": "bottom"},
        "xAxis": {"type": "value"},
        "yAxis": {"type": "value"},
        "series": [
            {
                "name": str(s.get("name", f"series{i+1}")),
                "type": "scatter",
                "data": [[xs[j], y] for j, y in enumerate(s.get("data", [])) if j < len(xs)],
            }
            for i, s in enumerate(series)
        ],
    }


def _to_float(value: str, fallback: int) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(fallback)
