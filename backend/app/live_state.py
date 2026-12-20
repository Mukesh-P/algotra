"""In-memory 'armed' state for live trading (step 1 of the two-step gate).

Deliberately NOT persisted: a process restart always returns to disarmed. Even
when armed, an order is only sent live if PAPER_TRADING=false AND the order is
individually confirmed (step 2, enforced in services/execution.py).
"""

from __future__ import annotations

import threading
import time

ARM_DURATION_SECONDS = 900  # armed state auto-expires after 15 minutes

_lock = threading.Lock()
_armed_until: float = 0.0


def arm(duration: int = ARM_DURATION_SECONDS) -> None:
    global _armed_until
    with _lock:
        _armed_until = time.time() + duration


def disarm() -> None:
    """Kill switch."""
    global _armed_until
    with _lock:
        _armed_until = 0.0


def is_armed() -> bool:
    return time.time() < _armed_until


def seconds_left() -> int:
    return max(0, int(_armed_until - time.time())) if is_armed() else 0
