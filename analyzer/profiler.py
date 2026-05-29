"""업로드 파일 구조 프로파일링.

보고서형 Excel(제목/메타 행, 병합 셀, 여러 표, 여러 시트)을 에이전트가 "보고"
판단할 수 있도록, 원시 그리드 미리보기 + 시트/병합셀 정보를 텍스트로 만든다.
이 텍스트를 분석 첫 턴 컨텍스트에 주입한다.
"""

from __future__ import annotations

import os

import pandas as pd

PREVIEW_ROWS = 15
PREVIEW_COLS = 12
MAX_SHEETS = 6


def profile_file(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xls", ".xlsm"):
        return _profile_excel(path)
    return _profile_csv(path)


def _grid_preview(df: pd.DataFrame) -> str:
    sub = df.iloc[:PREVIEW_ROWS, :PREVIEW_COLS]
    lines = []
    for idx, (_, row) in enumerate(sub.iterrows()):
        cells = []
        for v in row.tolist():
            s = "" if pd.isna(v) else str(v)
            cells.append(s[:18])
        lines.append(f"r{idx:<2} | " + " | ".join(cells))
    return "\n".join(lines)


def _profile_excel(path: str) -> str:
    out = ["[파일 구조 프로파일 - Excel]"]
    try:
        xls = pd.ExcelFile(path)
    except Exception as e:  # noqa: BLE001
        return f"[Excel 열기 실패: {e}]"

    out.append(f"시트 {len(xls.sheet_names)}개: {xls.sheet_names}")

    merged = _merged_ranges(path)

    for name in xls.sheet_names[:MAX_SHEETS]:
        try:
            full = pd.read_excel(path, sheet_name=name, header=None)
        except Exception as e:  # noqa: BLE001
            out.append(f"\n=== 시트 '{name}' 읽기 실패: {e} ===")
            continue
        out.append(f"\n=== 시트 '{name}' (약 {full.shape[0]}행 x {full.shape[1]}열) ===")
        if name in merged:
            out.append(f"병합 셀: {merged[name]}")
        out.append(f"행별 비어있지않은 셀 수(상위 {PREVIEW_ROWS}행): {_nonempty_counts(full)}")
        out.append("원시 미리보기 (header 없이 읽음):")
        out.append(_grid_preview(full))

    if len(xls.sheet_names) > MAX_SHEETS:
        out.append(f"\n(시트 {len(xls.sheet_names) - MAX_SHEETS}개 더 있음)")
    return "\n".join(out)


def _profile_csv(path: str) -> str:
    try:
        full = pd.read_csv(path, header=None, dtype=str, keep_default_na=False, na_values=[""])
    except Exception as e:  # noqa: BLE001
        return f"[CSV 미리보기 실패: {e}]"
    out = [
        "[파일 구조 프로파일 - CSV]",
        f"약 {full.shape[0]}행 x {full.shape[1]}열",
        f"행별 비어있지않은 셀 수(상위 {PREVIEW_ROWS}행): {_nonempty_counts(full)}",
        "원시 미리보기 (header 없이 읽음):",
        _grid_preview(full),
    ]
    return "\n".join(out)


def _nonempty_counts(df: pd.DataFrame) -> list[int]:
    head = df.iloc[:PREVIEW_ROWS]
    return [int(head.iloc[i].notna().sum()) for i in range(len(head))]


def _merged_ranges(path: str) -> dict[str, list[str]]:
    """xlsx/xlsm 의 시트별 병합 셀 범위(앞 20개)."""
    merged: dict[str, list[str]] = {}
    if not path.lower().endswith((".xlsx", ".xlsm")):
        return merged
    try:
        from openpyxl import load_workbook

        wb = load_workbook(path, data_only=True)
        for ws in wb.worksheets:
            ranges = [str(r) for r in ws.merged_cells.ranges]
            if ranges:
                merged[ws.title] = ranges[:20]
    except Exception:  # noqa: BLE001
        pass
    return merged
