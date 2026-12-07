#!/usr/bin/env python3
"""Pull the text an agent was asked to write out of its reply, and nothing else.

The queue posts some agent output straight to GitHub: the PR description and the closing
comment on each issue. It used to post the whole reply of the top-level `claude -p` session.
That session delegates to the gaia-lab-notebook subagent, and on PR #362 (issue #265, run of
2026-12-03) the subagent saved the description to /tmp/pr-body-265.md through Bash and the
session replied with a report ABOUT the description ("The lab-notebook agent wrote the PR
description and saved it to ..."). The report went up as the PR body.

Asking more firmly for "only the description" does not make that impossible. A delimiter
does: the prompt asks for the text between two marker lines, this script returns only what
lies between them, and a reply without them is a drafting failure. The queue then falls back
to its minimal body, which says drafting failed, instead of posting a report as the text.

Usage:
    python3 gaia_marked.py --instruction        # the paragraph to append to a drafting prompt
    claude -p ... | python3 gaia_marked.py      # the marked text on stdout; exit 1 if none
"""
from __future__ import annotations

import argparse
import sys

OPEN = "<<<GAIA_TEXT"
CLOSE = "GAIA_TEXT>>>"

INSTRUCTION = f"""\
HOW TO RETURN THE TEXT. Your final reply must contain the complete text, exactly as it should
be posted, between a line that reads {OPEN} and a line that reads {CLOSE}, each on its own
line. Only what lies between those two lines is posted; everything else in your reply is
discarded. Do not save the text to a file, and do not describe or summarise it in place of
writing it. If a subagent writes it, copy the subagent's text between the markers verbatim."""


def extract(reply: str) -> str | None:
    """Return the last complete marked block, trimmed of blank edge lines, or None.

    A blank edge line is a leading or trailing line that holds only whitespace. Interior
    blank lines and the indentation of the first and last non-blank lines are kept.

    The last block wins because a delegating session may quote the subagent's block before
    giving its own final one. An unclosed block, or one that is empty after trimming, counts
    as no block.
    """
    found: str | None = None
    buf: list[str] | None = None
    for line in reply.splitlines():
        marker = line.strip()
        if marker == OPEN:
            buf = []
        elif marker == CLOSE:
            if buf is not None:
                while buf and not buf[0].strip():
                    buf.pop(0)
                while buf and not buf[-1].strip():
                    buf.pop()
                if buf:
                    found = "\n".join(buf)
            buf = None
        elif buf is not None:
            buf.append(line)
    return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--instruction", action="store_true",
                    help="print the prompt paragraph that asks for marked text, then exit")
    args = ap.parse_args(argv)
    if args.instruction:
        print(INSTRUCTION)
        return 0
    text = extract(sys.stdin.read())
    if text is None:
        return 1
    sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
