"""Code Interpreter 방식의 데이터 분석 Agent.

Gemini(Google AI Studio)가 `run_python` 도구를 호출하면, 그 코드를
Jupyter 커널에서 실행하고 결과를 다시 모델에 돌려주는 루프를 돈다.
모델이 더 이상 도구를 호출하지 않고 최종 텍스트를 내놓으면 종료한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from google import genai
from google.genai import types

from kernel import JupyterKernel

SYSTEM_PROMPT = """\
너는 데이터 분석 전문가 에이전트다. 사용자가 업로드한 데이터 파일을 분석한다.

규칙:
- 분석은 반드시 `run_python` 도구로 Python 코드를 실행해서 수행한다. 추측하지 말고 코드로 확인한다.
- pandas, matplotlib 를 사용할 수 있다. 커널은 stateful 하므로 앞 단계에서 만든 변수를 계속 쓸 수 있다.
- 분석할 파일은 현재 작업 디렉토리에 `{filename}` 으로 있다. CSV 또는 Excel 이다.
- 먼저 데이터를 로드하고 구조(컬럼, 타입, 행 수, 샘플)를 파악한 뒤 사용자의 요청을 처리한다.
- 시각화가 도움이 되면 matplotlib 차트를 그린다(plt.show() 호출). 한글이 깨질 수 있으니 라벨은 영어로 쓴다.
- 한 번에 한 단계씩 코드를 실행하고, 결과를 본 뒤 다음 단계를 결정한다.
- 분석으로 얻은 핵심 집계 결과(차트로 보여줄 만한 것)는 `emit_dataset` 도구로 등록한다.
  ECharts 리포트가 이 데이터로 차트를 그린다. 표/집계 결과가 나오면 적극적으로 emit 한다.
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
                "분석으로 얻은 집계 결과(예: 그룹별 합계/평균, 시계열)를 넘긴다."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "name": types.Schema(type=types.Type.STRING, description="차트 제목."),
                    "chart_type": types.Schema(
                        type=types.Type.STRING,
                        description="bar | line | pie 중 하나.",
                    ),
                    "categories": types.Schema(
                        type=types.Type.ARRAY,
                        items=types.Schema(type=types.Type.STRING),
                        description="x축(또는 파이 항목) 라벨 목록.",
                    ),
                    "series_name": types.Schema(
                        type=types.Type.STRING, description="값 계열의 이름(예: 평균 매출)."
                    ),
                    "values": types.Schema(
                        type=types.Type.ARRAY,
                        items=types.Schema(type=types.Type.NUMBER),
                        description="categories 순서에 대응하는 숫자 값 목록.",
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
    datasets: list[dict] = field(default_factory=list)  # emit_dataset 로 등록된 차트 데이터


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
        prompt: str,
        max_steps: int = 12,
    ) -> AgentResult:
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT.format(filename=filename),
            tools=[RUN_PYTHON_TOOL, EMIT_DATASET_TOOL],
            temperature=0.2,
        )

        contents: list[types.Content] = [
            types.Content(role="user", parts=[types.Part(text=prompt)])
        ]
        result = AgentResult(answer="")

        for _ in range(max_steps):
            response = self._client.models.generate_content(
                model=self._model, contents=contents, config=config
            )
            candidate = response.candidates[0] if response.candidates else None
            content = candidate.content if candidate else None
            parts = (content.parts if content and content.parts else []) or []

            calls = [p.function_call for p in parts if p.function_call]
            if not calls:
                # 도구 호출 없음 -> 최종 답변(content 가 비어도 안전하게 처리)
                text = ""
                try:
                    text = (response.text or "").strip()
                except Exception:
                    text = ""
                if not text:
                    text = "".join(p.text for p in parts if getattr(p, "text", None)).strip()
                result.answer = text or "(모델이 답변을 반환하지 않았습니다.)"
                return result

            # 모델 턴(도구 호출 포함)을 대화에 추가
            contents.append(candidate.content)

            # 각 도구 호출 실행
            response_parts: list[types.Part] = []
            for call in calls:
                args = dict(call.args or {})
                if call.name == "emit_dataset":
                    # 평면 인자를 reporter 가 기대하는 표준 형태로 변환해 등록.
                    dataset = {
                        "name": args.get("name", "차트"),
                        "chart_type": args.get("chart_type", "bar"),
                        "categories": list(args.get("categories", [])),
                        "series": [
                            {
                                "name": args.get("series_name", "값"),
                                "data": list(args.get("values", [])),
                            }
                        ],
                    }
                    result.datasets.append(dataset)
                    response_parts.append(
                        types.Part.from_function_response(
                            name=call.name,
                            response={"status": f"'{dataset['name']}' 등록됨"},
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
