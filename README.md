# Data Analysis Agent (toy)

CSV/Excel 파일을 업로드하면 자연어 요청에 맞게 분석해 주는 Code Interpreter 방식의 에이전트.
LLM(Google AI Studio / Gemini)이 분석 코드를 생성하고, **Jupyter 커널**에서 실행하며
결과를 보고 다음 단계를 결정하는 루프를 돈다.

## 현재 범위

- ✅ **analyzer** 컨테이너 (REST API + Gemini + Jupyter 커널)
- ✅ **bot** 컨테이너 (Discord, 슬래시 커맨드 `/analyze`)

```
[Discord bot]  /analyze (prompt + 첨부파일)
     │  defer → REST
     ▼
[analyzer]  POST /analyze
     ├─ Gemini 가 run_python 도구 호출
     └─ Jupyter 커널에서 코드 실행 → 결과 피드백 루프
     │
     ▼  요약 + 차트 이미지
[Discord bot]  follow-up 메시지로 전송
```

## 구성

| 파일 | 역할 |
|------|------|
| `analyzer/app.py` | FastAPI REST (`POST /analyze`, `GET /health`) + 인증 |
| `analyzer/agent.py` | Gemini code-interpreter 루프 (function calling) |
| `analyzer/kernel.py` | Jupyter 커널 래퍼 (stdout/결과/그림/에러 수집) |
| `analyzer/config.py` | 환경변수 설정 |
| `analyzer/test_kernel.py` | 커널 스모크 테스트 (LLM 불필요) |
| `bot/main.py` | Discord 봇: `/analyze` 슬래시 커맨드 → analyzer 호출 → 결과 전송 |
| `bot/config.py` | 봇 환경변수 설정 |

## Discord 봇 사용

1. [Discord Developer Portal](https://discord.com/developers/applications) 에서 앱 생성 → **Bot Token** 발급.
2. OAuth2 URL Generator 로 scope `bot` + `applications.commands`, 권한 `Send Messages` / `Attach Files` 선택 후 서버에 초대.
3. `.env` 에 `DISCORD_TOKEN`, `DISCORD_GUILD_ID`, `ALLOWED_USER_ID` 채우기 (개발자 모드에서 "ID 복사").
4. `docker compose up --build` 후 Discord 에서:

   ```
   /analyze prompt:"지역별 평균 매출을 구하고 추세를 그려줘" file:[CSV/Excel 첨부] verbose:False
   ```

   - `ALLOWED_USER_ID` 본인만 사용 가능 (그 외에는 거부).
   - 분석이 길 수 있어 `defer` 후 결과를 follow-up 으로 전송.
   - `verbose:True` 면 생성된 분석 코드 단계도 함께 표시.

## 실행

```bash
cp .env.example .env      # GEMINI_API_KEY 등 채우기
docker compose up --build
```

### API 사용 예

```bash
curl -X POST http://localhost:8000/analyze \
  -H "X-API-Key: $API_KEY" \
  -F "prompt=월별 매출 추세를 분석하고 차트를 그려줘" \
  -F "file=@sales.xlsx"
```

응답:

```json
{
  "answer": "분석 요약 (한국어)",
  "steps": [{"code": "...", "output": "..."}],
  "images": ["data:image/png;base64,..."]
}
```

## 설계 결정 (toy 기준)

- **인증**: `API_KEY` 환경변수 설정 시 `X-API-Key` 헤더 검증 (본인만 사용). 비우면 검사 생략.
- **입력 형식**: `.csv`, `.xlsx`, `.xls` 만 허용.
- **세션 격리**: 요청마다 임시 작업 디렉토리 + 전용 커널 생성, 종료 시 정리.
- **시각화**: 커널에서 `%matplotlib inline` 으로 PNG 를 캡처해 data URI 로 반환.
- **봇 권한**: 슬래시 커맨드의 attachment 옵션으로 파일을 받으므로 message content intent 불필요.
- **보안 샌드박싱 / 메시지 큐 / 관측성**: 차후 과제 (현재 범위 밖).

## 테스트

```bash
pip install -r analyzer/requirements.txt
python -m ipykernel install --user --name python3
cd analyzer && python test_kernel.py     # LLM 키 없이 커널 동작 검증
```
