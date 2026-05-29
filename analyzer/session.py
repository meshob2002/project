"""멀티턴 세션 관리.

세션마다 Jupyter 커널 + 대화 히스토리(contents) + 작업 디렉토리를 보관해
후속 요청을 이어서 처리한다. TTL/용량 기반으로 오래된 세션을 정리(커널 종료)한다.
"""

from __future__ import annotations

import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field

from kernel import JupyterKernel


@dataclass
class Session:
    id: str
    kernel: JupyterKernel
    workdir: str
    filename: str
    contents: list = field(default_factory=list)  # genai Content 누적 히스토리
    last_access: float = field(default_factory=time.time)


class SessionManager:
    def __init__(self, ttl_seconds: int = 1800, max_sessions: int = 20):
        self._ttl = ttl_seconds
        self._max = max_sessions
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()

    def create(self, kernel: JupyterKernel, workdir: str, filename: str) -> Session:
        with self._lock:
            self._evict_locked()
            sid = uuid.uuid4().hex[:12]
            session = Session(id=sid, kernel=kernel, workdir=workdir, filename=filename)
            self._sessions[sid] = session
            return session

    def get(self, session_id: str | None) -> Session | None:
        if not session_id:
            return None
        with self._lock:
            session = self._sessions.get(session_id)
            if session:
                session.last_access = time.time()
            return session

    def _evict_locked(self) -> None:
        now = time.time()
        # TTL 만료
        for sid in [s for s, v in self._sessions.items() if now - v.last_access > self._ttl]:
            self._drop_locked(sid)
        # 용량 초과 시 가장 오래된 것부터
        while len(self._sessions) >= self._max:
            oldest = min(self._sessions.values(), key=lambda s: s.last_access)
            self._drop_locked(oldest.id)

    def _drop_locked(self, session_id: str) -> None:
        session = self._sessions.pop(session_id, None)
        if not session:
            return
        try:
            session.kernel.shutdown()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(session.workdir, ignore_errors=True)
