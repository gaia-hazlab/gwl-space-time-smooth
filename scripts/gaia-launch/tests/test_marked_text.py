"""gaia_marked.py: only the marked text from an agent's reply is ever posted to GitHub."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import gaia_marked  # noqa: E402

SCRIPT = HERE.parent / "gaia_marked.py"


def wrap(text: str) -> str:
    return f"{gaia_marked.OPEN}\n{text}\n{gaia_marked.CLOSE}"


def test_report_about_the_text_is_not_the_text():
    # What the PR #362 body actually was: a report, no markers.
    reply = ("The lab-notebook agent wrote the PR description and saved it to "
             "`/tmp/pr-body-265.md`. Nothing was pushed.")
    assert gaia_marked.extract(reply) is None


def test_marked_text_is_returned_without_the_surrounding_report():
    body = "## What #265 needed\n\nThe design record.\n\nCloses #265"
    reply = f"Here is the description.\n\n{wrap(body)}\n\nI read the diff first."
    assert gaia_marked.extract(reply) == body


def test_last_block_wins_when_a_session_quotes_the_subagent_first():
    reply = f"The subagent returned:\n{wrap('draft')}\nFinal:\n{wrap('final text')}"
    assert gaia_marked.extract(reply) == "final text"


@pytest.mark.parametrize("reply", [
    f"{gaia_marked.OPEN}\nnever closed",
    f"{gaia_marked.OPEN}\n\n   \n{gaia_marked.CLOSE}",
    f"{gaia_marked.CLOSE}\ntext\n",
])
def test_unclosed_empty_or_misordered_blocks_count_as_none(reply):
    assert gaia_marked.extract(reply) is None


def test_inner_blank_lines_and_indentation_are_kept():
    body = "para one\n\n    code line\n\npara two"
    assert gaia_marked.extract(wrap(f"\n{body}\n")) == body


def test_whitespace_only_edge_lines_are_trimmed():
    # Edge lines holding only spaces or tabs must not reach the posted text; the indentation
    # of the first and last real lines, and the blank line between them, must.
    body = "    indented first\n\n  last line"
    assert gaia_marked.extract(wrap(f"   \n\t\n{body}\n  \n\t ")) == body


def test_markers_tolerate_surrounding_whitespace():
    reply = f"  {gaia_marked.OPEN}  \ntext\n\t{gaia_marked.CLOSE}\n"
    assert gaia_marked.extract(reply) == "text"


def test_cli_exit_codes_and_output():
    ok = subprocess.run([sys.executable, str(SCRIPT)], input=wrap("body\nCloses #1"),
                        capture_output=True, text=True)
    assert ok.returncode == 0 and ok.stdout == "body\nCloses #1\n"
    bad = subprocess.run([sys.executable, str(SCRIPT)], input="a report, no markers",
                         capture_output=True, text=True)
    assert bad.returncode == 1 and bad.stdout == ""


def test_instruction_names_both_markers():
    out = subprocess.run([sys.executable, str(SCRIPT), "--instruction"],
                         capture_output=True, text=True, check=True).stdout
    assert gaia_marked.OPEN in out and gaia_marked.CLOSE in out
