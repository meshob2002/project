"""Code Interpreter 방식의 데이터 분석 Agent.

Gemini(Google AI Studio)가 `run_python` 도구를 호출하면 그 코드를 Jupyter 커널에서
실행하고 결과를 다시 모델에 돌려주는 루프를 돈다. `emit_dataset` 으로 차트 데이터를
등록하면 reporter 가 ECharts 로 렌더한다.

멀티턴: 대화 히스토리(`contents`)와 커널을 세션에 보관해 후속 요청을 이어서 처리한다.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field

from google import genai
from google.genai import errors, types

from kernel import JupyterKernel

log = logging.getLogger("agent")

# 함수호출 생성 실패(MALFORMED)·과금/속도 제한(429)·일시 장애(503) 대응 한도.
_MALFORMED = "MALFORMED_FUNCTION_CALL"
_MAX_RETRIES = 5

SYSTEM_PROMPT = """\
너는 데이터 분석 전문가 에이전트다. 사용자가 업로드한 데이터 파일을 분석한다.

규칙:
- 분석은 반드시 `run_python` 도구로 Python 코드를 실행해서 수행한다. 추측하지 말고 코드로 확인한다.
- pandas, matplotlib 를 사용할 수 있다. 커널은 stateful 하므로 앞 단계/이전 턴에서 만든 변수를 계속 쓸 수 있다.
- 분석할 파일은 현재 작업 디렉토리에 `{filename}` 으로 있다.
- **Excel 은 깔끔한 표가 아닐 수 있다.** 제목/메타 행, 병합 셀, 다단계 헤더, 한 시트의 여러 표,
  여러 시트가 섞인 '보고서형' 일 수 있다. 제공된 [파일 구조 프로파일] 을 먼저 읽고, 실제 데이터 표의
  위치(시트, 시작 행, 헤더 행 수)를 파악한 뒤 `pd.read_excel(sheet_name=..., header=..., skiprows=...)`
  로 정확히 로드한다. 필요하면 openpyxl 로 raw 셀을 직접 확인한다. 보고서 본문(서술) 영역이 있으면
  그 맥락도 분석에 활용한다.
- 시각화가 도움이 되면 matplotlib 차트를 그린다(plt.show()). 한글이 깨질 수 있으니 라벨은 영어로.
- 한 번에 한 단계씩 코드를 실행하고, 결과를 본 뒤 다음 단계를 결정한다.
- 분석으로 얻은 핵심 집계 결과는 `emit_dataset` 도구로 등록한다(리포트 차트로 그려진다).
  - chart_type: bar | line | area | pie | scatter
  - 같은 차트에 여러 계열을 넣으려면 동일한 `chart_group` 값으로 여러 번 호출한다(categories 는 동일하게).
  - scatter 는 categories 에 x 값(숫자 문자열), values 에 y 값을 넣는다.
- 멀티턴 대화다. 이전 턴의 데이터/변수/맥락이 유지되므로 후속 요청은 이어서 처리한다.
- 충분히 분석했으면 도구를 더 호출하지 말고 한국어로 결과를 요약·설명하며 마무리한다.
"""

RUN_PYTHON_TOOL = types.Tool(
    function_declarations=[
        types.FunctionDeclaration(
            name="run_python",
            description="Jupyter 커널에서 Python 코드를 실행하고 stdout/결과/그림/에러를 돌려받는다.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "code": types.Schema(
                        type=types.Type.STRING,
                        description="실행할 Python 코드.",
                    ),
                },
                required=["code"],
            ),
        )
    ]
)

EMIT_DATASET_TOOL = types.Tool(
    function_declarations=[
        types.FunctionDeclaration(
            name="emit_dataset",
            description=(
                "리포트의 ECharts 차트로 만들 구조화된 데이터를 등록한다. "
                "분석으로 얻은 집계 결과(그룹별 합계/평균, 시계열, 분포 등)를 넘긴다."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "name": types.Schema(type=types.Type.STRING, description="차트 제목."),
                    "chart_type": types.Schema(
                        type=types.Type.STRING,
                        description="bar | line | area | pie | scatter 중 하나.",
                    ),
                    "categories": types.Schema(
                        type=types.Type.ARRAY,
                        items=types.Schema(type=types.Type.STRING),
                        description="x축(또는 파이 항목/scatter x) 라벨 목록.",
                    ),
                    "series_name": types.Schema(
                        type=types.Type.STRING, description="값 계열의 이름(예: 평균 매출)."
                    ),
                    "values": types.Schema(
                        type=types.Type.ARRAY,
                        items=types.Schema(type=types.Type.NUMBER),
                        description="categories 순서에 대응하는 숫자 값 목록.",
                    ),
                    "chart_group": types.Schema(
                        type=types.Type.STRING,
                        description="(선택) 여러 계열을 한 차트에 합칠 때 쓰는 그룹 키. 비우면 단일 차트.",
                    ),
                },
                required=["name", "chart_type", "categories", "series_name", "values"],
            ),
        )
    ]
)


@dataclass
class Step:
    code: str
    output: str


@dataclass
class AgentResult:
    answer: str
    steps: list[Step] = field(default_factory=list)
    images: list[str] = field(default_factory=list)  # base64 PNG
    datasets: list[dict] = field(default_factory=list)  # 이번 턴에 등록된 차트 데이터


class AnalysisAgent:
    def __init__(self, api_key: str, model: str = "gemini-2.5-flash"):
        self._api_key = api_key
        self._model = model
        self._client_obj: genai.Client | None = None

    @property
    def _client(self) -> genai.Client:
        # 키가 없어도 import/health 가 가능하도록 지연 생성
        if self._client_obj is None:
            if not self._api_key:
                raise RuntimeError("GEMINI_API_KEY 가 설정되지 않았습니다.")
            self._client_obj = genai.Client(api_key=self._api_key)
        return self._client_obj

    def run(
        self,
        kernel: JupyterKernel,
        filename: str,
        user_message: str,
        contents: list,
        max_steps: int = 12,
    ) -> AgentResult:
        """한 턴을 실행한다.

        contents: 세션의 누적 대화 히스토리(genai Content 리스트). 이 리스트를 직접 변경하므로
        호출자가 세션에 보관해 다음 턴에 다시 넘기면 멀티턴이 된다.
        """
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT.format(filename=filename),
            tools=[RUN_PYTHON_TOOL, EMIT_DATASET_TOOL],
            temperature=0.2,
        )

        contents.append(types.Content(role="user", parts=[types.Part(text=user_message)]))
        result = AgentResult(answer="")

        for _ in range(max_steps):
            candidate = self._generate(contents, config)
            content = candidate.content if candidate else None
            parts = (content.parts if content and content.parts else []) or []

            calls = [p.function_call for p in parts if p.function_call]
            if not calls:
                # 도구 호출 없음 -> 최종 답변(content 가 비어도 안전하게 처리)
                text = "".join(p.text for p in parts if getattr(p, "text", None)).strip()
                result.answer = text or "(모델이 답변을 반환하지 않았습니다.)"
                if content is not None:
                    contents.append(content)
                return result

            # 모델 턴(도구 호출 포함)을 대화에 추가
            contents.append(content)

            # 각 도구 호출 실행
            response_parts: list[types.Part] = []
            for call in calls:
                args = dict(call.args or {})
                if call.name == "emit_dataset":
                    result.datasets.append(_to_dataset(args))
                    response_parts.append(
                        types.Part.from_function_response(
                            name=call.name,
                            response={"status": f"'{args.get('name', '?')}' 등록됨"},
                        )
                    )
                    continue

                code = args.get("code", "")
                exec_result = kernel.execute(code)
                result.steps.append(Step(code=code, output=exec_result.as_feedback()))
                result.images.extend(exec_result.images)
                response_parts.append(
                    types.Part.from_function_response(
                        name=call.name,
                        response={"output": exec_result.as_feedback()},
                    )
                )

            contents.append(types.Content(role="user", parts=response_parts))

        result.answer = "최대 분석 단계에 도달했습니다. 지금까지의 실행 결과를 참고하세요."
        return result

    def _generate(self, contents: list, config: types.GenerateContentConfig):
        """generate_content 호출에 재시도를 입힌다.

        - 429(RESOURCE_EXHAUSTED): 응답이 알려준 retryDelay(또는 백오프)만큼 대기 후 재시도.
        - 503(UNAVAILABLE): 지수 백오프 재시도.
        - MALFORMED_FUNCTION_CALL: 빈 응답이 오므로 같은 입력으로 다시 생성(re-roll).
        """
        last_candidate = None
        for attempt in range(_MAX_RETRIES):
            try:
                response = self._client.models.generate_content(
                    model=self._model, contents=contents, config=config
                )
            except errors.ClientError as e:
                if getattr(e, "code", None) == 429 and attempt < _MAX_RETRIES - 1:
                    delay = _retry_delay(str(e)) or (2 ** attempt)
                    log.warning("rate limited (429), %ss 대기 후 재시도", delay)
                    time.sleep(delay)
                    continue
                raise
            except errors.ServerError:
                if attempt < _MAX_RETRIES - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise

            last_candidate = response.candidates[0] if response.candidates else None
            reason = str(getattr(last_candidate, "finish_reason", "") or "")
            if _MALFORMED in reason and attempt < _MAX_RETRIES - 1:
                log.warning("malformed function call, 재생성 (attempt %d)", attempt + 1)
                time.sleep(1)
                continue
            return last_candidate
        return last_candidate


def _retry_delay(message: str) -> float | None:
    """429 메시지의 retryDelay(예: 'retry in 15.7s')에서 대기 초를 추출."""
    m = re.search(r"retry in ([\d.]+)s", message) or re.search(r"retryDelay['\":\s]+([\d.]+)", message)
    if m:
        try:
            return min(float(m.group(1)) + 1, 60)
        except ValueError:
            return None
    return None


def _to_dataset(args: dict) -> dict:
    """emit_dataset 의 평면 인자를 reporter 가 기대하는 표준 형태로 변환."""
    return {
        "name": args.get("name", "차트"),
        "chart_type": args.get("chart_type", "bar"),
        "categories": list(args.get("categories", [])),
        "chart_group": args.get("chart_group") or None,
        "series": [
            {
                "name": args.get("series_name", "값"),
                "data": list(args.get("values", [])),
            }
        ],
    }
