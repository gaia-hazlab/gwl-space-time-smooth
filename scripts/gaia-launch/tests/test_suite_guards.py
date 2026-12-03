"""The root conftest.py caps BLAS threads and fails a test that runs too long.

Each case runs pytest in a child process on a throwaway test file, next to a copy of the
repository's conftest.py, so the guard is exercised exactly as the suite loads it.
AI-assisted: written with Claude Code.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

ROOT_CONFTEST = Path(__file__).resolve().parents[3] / "conftest.py"


def _run(tmp_path: Path, body: str, **env_extra: str) -> tuple[subprocess.CompletedProcess, float]:
    shutil.copy(ROOT_CONFTEST, tmp_path / "conftest.py")
    (tmp_path / "test_child.py").write_text(textwrap.dedent(body))
    env = {**os.environ, **env_extra}
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        str(tmp_path)], cwd=tmp_path, env=env, capture_output=True,
                       text=True, timeout=120)
    return r, time.monotonic() - t0


def test_a_slow_test_fails_at_the_limit_and_the_next_test_still_runs(tmp_path):
    r, wall = _run(tmp_path, """
        import time
        def test_slow():
            time.sleep(30)
        def test_after():
            assert True
    """, TEST_TIMEOUT_S="1")
    out = r.stdout + r.stderr
    assert r.returncode == 1, out
    assert "1 failed, 1 passed" in out, out
    assert "TEST_TIMEOUT_S=1" in out, out
    assert wall < 25, wall


def test_code_that_ignores_the_alarm_is_killed_at_twice_the_limit_with_a_stack(tmp_path):
    # Blocking SIGALRM stands in for native code that never returns to the interpreter.
    r, wall = _run(tmp_path, """
        import signal, time
        def test_stuck():
            signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGALRM])
            time.sleep(30)
    """, TEST_TIMEOUT_S="1")
    assert r.returncode != 0
    assert "test_stuck" in r.stderr, r.stderr      # faulthandler's stack reached the real stderr
    assert wall < 25, wall


def test_blas_pools_run_one_thread_even_when_a_plugin_loaded_numpy_first(tmp_path):
    # zarr's pytest plugin imports numpy before conftest.py runs; the env vars alone left
    # OpenBLAS at one thread per core. This reads the live pool size, not the variable.
    r, _ = _run(tmp_path, """
        import os
        import numpy  # noqa: F401
        from threadpoolctl import threadpool_info
        def test_pools():
            assert os.environ["OMP_NUM_THREADS"] == "1"
            pools = [p for p in threadpool_info() if p["user_api"] == "blas"]
            assert pools, threadpool_info()
            assert all(p["num_threads"] == 1 for p in pools), pools
    """, OMP_NUM_THREADS="48")
    assert r.returncode == 0, r.stdout + r.stderr


def test_zero_turns_the_limit_off(tmp_path):
    r, _ = _run(tmp_path, """
        import time
        def test_slowish():
            time.sleep(2)
    """, TEST_TIMEOUT_S="0")
    assert r.returncode == 0, r.stdout + r.stderr
