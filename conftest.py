"""Suite-wide guards: one BLAS/OpenMP thread per test process, and a per-test time limit.

Why the thread cap. On a shared 48-core host, numpy's BLAS starts one thread per core in
every pytest process. When several agents run pytest at once, those threads fight for the
cores. On 2026-12-01, at load average 36,
tests/test_prior_calibration.py::test_holdout_scores_are_calibrated_when_the_model_is_right
passed in 2.5 s with one thread and was still running after 300 s (10,547 s of CPU) without
the cap. In the 2026-11-27 queue run on #275 the full suite stalled the same way eight times,
and the agents spent about 85 minutes waiting on it. With the cap, the whole suite took 88 s
on the same host at the same load.

The cap is set here, not in the pixi `test` task, so it also covers `pixi run pytest <file>`
and `python -m pytest`, which is how agents run targeted tests. The environment variables
cover libraries loaded later; threadpoolctl resizes pools a plugin has already loaded.
TEST_THREADS overrides the count.

Why the time limit. The slowest test took 19.4 s with the cap. A test running past
TEST_TIMEOUT_S (default 120 s; 0 turns it off) FAILS with a message instead of holding up the
suite until an outer 10-minute timeout kills everything. SIGALRM interrupts Python code. Native
code that never returns to Python cannot be interrupted that way, so at twice the limit
faulthandler prints every thread's stack to the real stderr and exits the process.
POSIX only; on a platform without SIGALRM the limit is not enforced.

AI-assisted: written with Claude Code.
"""
from __future__ import annotations

import faulthandler
import os
import signal
import sys
import threading

_NUMPY_WAS_LOADED = "numpy" in sys.modules
_THREADS = os.environ.get("TEST_THREADS", "1")
for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
             "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS", "NUMBA_NUM_THREADS"):
    os.environ[_var] = _THREADS

import pytest  # noqa: E402  (the environment must be set before anything imports numpy)

# The variables above reach only libraries loaded from here on. A pytest plugin can load
# numpy before this file runs (zarr's `zarr.testing` plugin does, and OpenBLAS then had 48
# threads), so resize every pool that is already loaded as well.
try:
    from threadpoolctl import threadpool_limits
    _limits = threadpool_limits(limits=int(_THREADS))   # held for the whole session
    _CAP_APPLIED = True
except ImportError:
    _CAP_APPLIED = False

_TIMEOUT_S = float(os.environ.get("TEST_TIMEOUT_S", "120"))
_stderr = None  # a dup of the real stderr; pytest's fd capture would swallow the stack dump


def pytest_configure(config):
    global _stderr
    if _NUMPY_WAS_LOADED and not _CAP_APPLIED:
        # Something imported numpy before this file ran, so its BLAS pool already has its size.
        print("conftest.py: numpy was imported before the thread cap was set and threadpoolctl "
              "is missing; BLAS may run one thread per core", file=sys.stderr)
    # Global capture is suspended during pytest_configure, so fd 2 is the terminal here.
    _stderr = os.fdopen(os.dup(2), "w")


def pytest_unconfigure(config):
    if _stderr is not None:
        _stderr.close()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    if (_TIMEOUT_S <= 0 or not hasattr(signal, "SIGALRM")
            or threading.current_thread() is not threading.main_thread()):
        return (yield)

    def _expired(signum, frame):
        pytest.fail(f"{item.nodeid} ran longer than TEST_TIMEOUT_S={_TIMEOUT_S:g} s. "
                    f"Check for BLAS oversubscription (TEST_THREADS={_THREADS}) or a hang.",
                    pytrace=True)

    previous = signal.signal(signal.SIGALRM, _expired)
    signal.setitimer(signal.ITIMER_REAL, _TIMEOUT_S)
    faulthandler.dump_traceback_later(2 * _TIMEOUT_S, exit=True, file=_stderr or sys.__stderr__)
    try:
        return (yield)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        faulthandler.cancel_dump_traceback_later()
