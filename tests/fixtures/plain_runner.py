"""A CLI test runner, and a text helper, that ignore ANSI colour codes.

Some environments force colour: CI exports ``FORCE_COLOR``, and Typer turns
``GITHUB_ACTIONS`` into a forced terminal. Rich then styles parts of a
rendered message -- an option name comes out as ``-`` plus an escape code plus
``-agent`` -- so a plain substring check for ``--agent`` fails there while
passing on a normal terminal. Stripping the escapes once keeps every assertion
about the *text*, never the colouring, whatever shell runs the suite.
"""

from __future__ import annotations

import re
from typing import Any

from typer.testing import CliRunner

ANSI_ESCAPE = re.compile(rb"\x1b\[[0-9;]*m")


def strip_ansi(data: bytes) -> bytes:
    """``data`` without ANSI colour and style codes."""
    return ANSI_ESCAPE.sub(b"", data)


class PlainRunner(CliRunner):
    """A :class:`CliRunner` whose captured output has ANSI styling removed."""

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        result = super().invoke(*args, **kwargs)
        result.stdout_bytes = strip_ansi(result.stdout_bytes or b"")
        result.stderr_bytes = strip_ansi(result.stderr_bytes or b"")
        # Click 8.2+ also keeps the interleaved stream behind ``result.output``.
        if getattr(result, "output_bytes", None) is not None:
            result.output_bytes = strip_ansi(result.output_bytes)
        return result
