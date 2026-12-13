"""How often the full-screen app tests poll while they wait for a background job.

The app captures the session on a worker thread. A test waits for it with a
loop that checks a condition and then calls ``pilot.pause(POLL_SECONDS)``.

Before Python 3.13, Windows' ``time.monotonic()`` (the clock asyncio uses)
moves in steps of about 15.6 ms, and asyncio runs a timer that is due within
one step at once. A 10 ms pause then hardly sleeps: the polling loop keeps
the main thread busy, and the worker thread waits for the interpreter lock
after each file-system call. Measured on Windows 11 with Python 3.11: one
capture took 17 s instead of 0.4 s, so the tests' own time limits ran out.

Polling no faster than two clock steps lets the worker run. Where the clock is
fine-grained (macOS, Linux, Windows from Python 3.13) the pause stays 10 ms,
exactly as before.
"""

from __future__ import annotations

import time

_BASE_POLL_SECONDS = 0.01


def poll_seconds(clock_resolution: float) -> float:
    """The polling pause for a clock that moves in steps of ``clock_resolution`` seconds."""
    return max(_BASE_POLL_SECONDS, 2 * clock_resolution)


POLL_SECONDS = poll_seconds(time.get_clock_info("monotonic").resolution)
