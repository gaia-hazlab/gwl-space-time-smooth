"""No queue loop that reaches an agent may read its list from stdin.

`claude -p` reads piped stdin into its prompt. A `while read ... done < list` loop that runs an
agent inside it therefore loses the rest of the list to the first agent call. On 2026-12-03 the
queue stopped after 2 of 3 approved batches this way. Verified by experiment: three lines piped
in, the loop read one, `claude -p` ran, and zero lines were left for the loop.
"""
from __future__ import annotations

import re
from pathlib import Path

QUEUE = Path(__file__).resolve().parents[2] / "gaia_run_queue.sh"

FUNC_DEF = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*\(\)\s*\{")
WHILE_READ = re.compile(r"^(\s*)while\b.*\bread\b")
FD_READ = re.compile(r"\bread\b.*<&[3-9]\b")


def _functions(lines: list[str]) -> dict[str, str]:
    """Top-level shell functions: name -> body text (up to the closing brace in column 0)."""
    out, name, buf = {}, None, []
    for line in lines:
        m = FUNC_DEF.match(line)
        if m and name is None:
            name, buf = m.group(1), []
            continue
        if name is not None:
            if line.startswith("}"):
                out[name] = "\n".join(buf)
                name = None
            else:
                buf.append(line)
    return out


def _reaches_agent(text: str, funcs: dict[str, str], seen: frozenset = frozenset()) -> bool:
    if "claude -p" in text:
        return True
    for fname, body in funcs.items():
        if fname not in seen and re.search(rf"\b{fname}\b", text):
            if _reaches_agent(body, funcs, seen | {fname}):
                return True
    return False


def _read_loops(lines: list[str]):
    """Yield (line number, header, body) for each `while ... read` loop, matched by indent."""
    for i, line in enumerate(lines):
        m = WHILE_READ.match(line)
        if not m:
            continue
        indent = m.group(1)
        for j in range(i + 1, len(lines)):
            if re.match(rf"^{indent}done\b", lines[j]):
                yield i + 1, line, "\n".join(lines[i + 1:j])
                break


def test_loops_that_run_agents_read_their_list_on_a_descriptor():
    lines = QUEUE.read_text().splitlines()
    funcs = _functions(lines)
    agent_loops = [(n, h) for n, h, body in _read_loops(lines) if _reaches_agent(body, funcs)]
    # The batch, per-issue and conflict loops all run agents; if this finds none, the parser broke.
    assert len(agent_loops) >= 3, agent_loops
    on_stdin = [f"line {n}: {h.strip()}" for n, h in agent_loops if not FD_READ.search(h)]
    assert not on_stdin, "these loops read stdin and run an agent inside:\n" + "\n".join(on_stdin)
