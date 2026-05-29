"""Jupyter 커널 래퍼.

jupyter_client 로 IPython 커널을 띄우고, 코드를 실행한 뒤
표준출력 / 실행 결과 / 그림(matplotlib PNG) / 에러를 수집한다.
세션(파일 분석 단위)마다 커널을 하나씩 띄워 DataFrame 등 상태를 유지한다.
"""

from __future__ import annotations

import base64
import queue
from dataclasses import dataclass, field

from jupyter_client import KernelManager


@dataclass
class ExecResult:
    """단일 코드 셀 실행 결과."""

    stdout: str = ""
    text_results: list[str] = field(default_factory=list)  # execute_result / 마지막 표현식
    images: list[str] = field(default_factory=list)  # base64 PNG
    error: str | None = None  # traceback (있으면 실행 실패)

    @property
    def ok(self) -> bool:
        return self.error is None

    def as_feedback(self) -> str:
        """LLM 에게 다시 돌려줄 텍스트 요약."""
        parts: list[str] = []
        if self.stdout.strip():
            parts.append(f"[stdout]\n{self.stdout.strip()}")
        for r in self.text_results:
            if r.strip():
                parts.append(f"[result]\n{r.strip()}")
        if self.images:
            parts.append(f"[{len(self.images)}개의 그림이 생성되었습니다]")
        if self.error:
            parts.append(f"[error]\n{self.error.strip()}")
        if not parts:
            parts.append("[실행 완료 - 출력 없음]")
        return "\n\n".join(parts)


class JupyterKernel:
    """IPython 커널 하나를 감싸는 래퍼. 사용 후 반드시 shutdown() 호출."""

    def __init__(self, workdir: str, startup_timeout: int = 60):
        self._km = KernelManager(kernel_name="python3")
        # 업로드된 파일이 있는 작업 디렉토리에서 커널 기동
        self._km.start_kernel(cwd=workdir)
        self._kc = self._km.client()
        self._kc.start_channels()
        self._kc.wait_for_ready(timeout=startup_timeout)
        # inline 백엔드를 켜야 plt.show() 가 display_data(PNG)로 잡힌다.
        self.execute("%matplotlib inline")

    def execute(self, code: str, timeout: int = 120) -> ExecResult:
        """코드를 실행하고 idle 이 될 때까지 iopub 메시지를 수집한다."""
        result = ExecResult()
        msg_id = self._kc.execute(code)

        while True:
            try:
                msg = self._kc.get_iopub_msg(timeout=timeout)
            except queue.Empty:
                result.error = f"실행이 {timeout}초 안에 끝나지 않아 중단되었습니다."
                self._km.interrupt_kernel()
                break

            # 우리가 보낸 실행 요청에 대한 메시지만 처리
            if msg.get("parent_header", {}).get("msg_id") != msg_id:
                continue

            msg_type = msg["msg_type"]
            content = msg["content"]

            if msg_type == "stream":
                result.stdout += content.get("text", "")
            elif msg_type in ("execute_result", "display_data"):
                data = content.get("data", {})
                if "image/png" in data:
                    result.images.append(data["image/png"])
                elif "text/plain" in data:
                    result.text_results.append(data["text/plain"])
            elif msg_type == "error":
                result.error = _strip_ansi("\n".join(content.get("traceback", [])))
            elif msg_type == "status" and content.get("execution_state") == "idle":
                break

        return result

    def shutdown(self) -> None:
        try:
            self._kc.stop_channels()
        finally:
            self._km.shutdown_kernel(now=True)


def _strip_ansi(text: str) -> str:
    """traceback 의 ANSI 색상 코드 제거."""
    import re

    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def png_to_data_uri(b64png: str) -> str:
    return f"data:image/png;base64,{b64png}"


def decode_png(b64png: str) -> bytes:
    return base64.b64decode(b64png)
