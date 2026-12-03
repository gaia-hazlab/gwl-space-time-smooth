## Running tests

The queue runs `pixi run test` on the whole branch after the batch. You do not need to prove
the full suite passes; you need to prove your change works.

- Run the tests for the files you changed, by path:
  `pixi run pytest -q -p no:cacheprovider tests/test_<module>.py`.
- Only the Debugger runs the full suite (`pixi run test`), once per issue, after the last code
  change. The Scientific Coder, the Auditor and any fix or recheck round run targeted tests
  only.
- The full suite takes about 90 s: 430 tests in 88 s at load average 36 on the 48-core host,
  and about 90 s on CI. If it has not finished in 5 minutes, something is wrong. Stop it, run
  it once more with `--durations=15` to find the slow test, and report that. Do not rerun it
  hoping for a different result, and do not wait on it in a loop.
- The root `conftest.py` caps BLAS and OpenMP at one thread per test process and fails any test
  that runs past 120 s. Do not raise `TEST_THREADS` or `TEST_TIMEOUT_S` to get a test through.
  A test that needs more is a finding to report.

Orchestrator: paste this section into every brief you write for a subagent that runs code.
