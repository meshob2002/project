# Data Analysis Agent (toy)

CSV/Excel 파일을 업로드하면 자연어 요청에 맞게 분석해 주는 Code Interpreter 방식의 에이전트.
LLM(Google AI Studio / Gemini)이 분석 코드를 생성하고, **Jupyter 커널**에서 실행하며
결과를 보고 다음 단계를 결정하는 루프를 돈다.

## 현재 범위

- ✅ **analyzer** 컨테이너 — REST + Gemini + Jupyter 커널. 분석 후 차트용 데이터(`emit_dataset`)도 반환
- ✅ **reporter** 컨테이너 — 데이터셋 → ECharts(CDN) 단일 HTML 리포트 생성
- ✅ **orchestrator** 컨테이너 — analyzer → reporter 파이프라인 조율
- ✅ **bot** 컨테이너 — Discord 슬래시 커맨드 `/analyze`, 결과 요약 + `report.html` 첨부

```
[Discord bot]  /analyze (prompt + 첨부파일)
     │  defer → POST /run
     ▼
[orchestrator]
     ├─▶ [analyzer]  POST /analyze
     │       ├─ Gemini 가 run_python / emit_dataset 도구 호출
     │       └─ Jupyter 커널 실행 → {answer, datasets}
     └─▶ [reporter]  POST /report
             └─ datasets → ECharts option → 단일 HTML
     │
     ▼  {answer, html}
[Discord bot]  요약 + report.html 파일 전송
```

## 구성

| 파일 | 역할 |
|------|------|
| `analyzer/app.py` | FastAPI REST (`POST /analyze`, `GET /health`) + 인증 |
| `analyzer/agent.py` | Gemini code-interpreter 루프 (`run_python` + `emit_dataset`) |
| `analyzer/kernel.py` | Jupyter 커널 래퍼 (stdout/결과/그림/에러 수집) |
| `analyzer/test_kernel.py` | 커널 스모크 테스트 (LLM 불필요) |
| `reporter/app.py` | FastAPI REST (`POST /report`) |
| `reporter/report.py` | 리포트 에이전트: Gemini 서술(구조화 출력) + HTML 렌더 |
| `reporter/echarts.py` | 데이터셋 → ECharts option(bar/line/pie) 변환 |
| `orchestrator/app.py` | `POST /run`: analyzer → reporter 순차 호출 결합 |
| `bot/main.py` | Discord 봇: `/analyze` → orchestrator 호출 → 요약 + HTML 전송 |

## Discord 봇 사용

1. [Discord Developer Portal](https://discord.com/developers/applications) 에서 앱 생성 → **Bot Token** 발급.
2. OAuth2 URL Generator 로 scope `bot` + `applications.commands`, 권한 `Send Messages` / `Attach Files` 선택 후 서버에 초대.
3. `.env` 에 `DISCORD_TOKEN`, `DISCORD_GUILD_ID`, `ALLOWED_USER_ID` 채우기 (개발자 모드에서 "ID 복사").
4. `docker compose up --build` 후 Discord 에서:

   ```
   /analyze prompt:"지역별 평균 매출을 구하고 추세를 그려줘" file:[CSV/Excel 첨부] preview:False
   ```

   - `ALLOWED_USER_ID` 본인만 사용 가능 (그 외에는 거부).
   - 분석이 길 수 있어 `defer` 후 결과를 follow-up 으로 전송.
   - 결과로 분석 요약 + **`report.html`**(ECharts 인터랙티브 차트) 첨부 → 브라우저로 열람.
   - `preview:True` 면 matplotlib 정적 차트 이미지도 함께 첨부.

## 실행

```bash
cp .env.example .env      # GEMINI_API_KEY 등 채우기
docker compose up --build
```

### API 사용 예

orchestrator 의 `/run` 이 분석+리포트 전체 파이프라인의 진입점이다 (host 8000 에 매핑).

```bash
curl -X POST http://localhost:8000/run \
  -H "X-API-Key: $API_KEY" \
  -F "prompt=지역별 평균 매출과 월별 추세를 분석해줘" \
  -F "file=@sales.csv" -o response.json
```

응답:

```json
{
  "answer": "분석 요약 (한국어)",
  "html": "<!DOCTYPE html> ... ECharts 리포트 ...",
  "datasets": [{"name": "...", "chart_type": "bar", "categories": [...], "series": [...]}],
  "images": ["data:image/png;base64,..."]
}
```

> 개별 서비스도 직접 호출 가능: `analyzer` `POST /analyze`(파일+프롬프트 → `answer`/`datasets`),
> `reporter` `POST /report`(JSON `{answer, datasets}` → `{html}`).

## 설계 결정 (toy 기준)

- **인증**: `API_KEY` 환경변수 설정 시 `X-API-Key` 헤더 검증 (본인만 사용). 비우면 검사 생략.
- **입력 형식**: `.csv`, `.xlsx`, `.xls` 만 허용.
- **세션 격리**: 요청마다 임시 작업 디렉토리 + 전용 커널 생성, 종료 시 정리.
- **시각화**: analyzer 는 `%matplotlib inline` PNG(미리보기) + `emit_dataset` 구조화 데이터를 모두 반환.
  인터랙티브 차트는 reporter 가 ECharts 로 렌더.
- **차트 데이터 도구**: `emit_dataset` 은 평면 스키마(`categories`+`series_name`+`values`)를 쓴다.
  깊게 중첩된 스키마는 Gemini 에서 `MALFORMED_FUNCTION_CALL` 을 유발하기 쉬워 단일 시리즈로 평탄화.
- **리포트 서술**: reporter 는 Gemini 구조화 출력으로 제목/요약/차트 코멘트를 생성하되,
  실패 시 analyzer 의 `answer` 로 폴백(차트는 데이터 기반이라 항상 정상 렌더).
- **봇 권한**: 슬래시 커맨드 attachment 옵션으로 파일을 받으므로 message content intent 불필요.
- **보안 샌드박싱 / 메시지 큐 / 관측성**: 차후 과제 (현재 범위 밖).

## 테스트

```bash
pip install -r analyzer/requirements.txt
python -m ipykernel install --user --name python3
cd analyzer && python test_kernel.py     # LLM 키 없이 커널 동작 검증
```
