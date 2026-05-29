"""Gemini 없이 Jupyter 커널 래퍼만 검증하는 스모크 테스트.

실행:  python -m pytest analyzer/test_kernel.py  (또는 python analyzer/test_kernel.py)
"""

import os
import tempfile

from kernel import JupyterKernel


def test_stdout_and_state():
    with tempfile.TemporaryDirectory() as d:
        k = JupyterKernel(workdir=d)
        try:
            r1 = k.execute("x = 21\nprint(x * 2)")
            assert r1.ok, r1.error
            assert "42" in r1.stdout
            # stateful: 이전 변수 유지
            r2 = k.execute("x + 1")
            assert r2.ok
            assert any("22" in t for t in r2.text_results)
        finally:
            k.shutdown()


def test_error_capture():
    with tempfile.TemporaryDirectory() as d:
        k = JupyterKernel(workdir=d)
        try:
            r = k.execute("1 / 0")
            assert not r.ok
            assert "ZeroDivisionError" in (r.error or "")
        finally:
            k.shutdown()


def test_matplotlib_image():
    with tempfile.TemporaryDirectory() as d:
        k = JupyterKernel(workdir=d)
        try:
            code = (
                "import matplotlib.pyplot as plt\n"
                "plt.plot([1, 2, 3], [4, 5, 6])\n"
                "plt.show()"
            )
            r = k.execute(code)
            assert r.ok, r.error
            assert len(r.images) >= 1
        finally:
            k.shutdown()


if __name__ == "__main__":
    test_stdout_and_state()
    test_error_capture()
    test_matplotlib_image()
    print("모든 커널 테스트 통과 ✅")
