"""Signal generation for the '30% in 15 days' family of strategies.

The trigger is a trailing return over `lookback` trading days crossing a
`threshold`. Two directions:
  - 'up'   : trailing return >= +threshold  (the classic +30%/15d breakout)
  - 'down' : trailing return <= -threshold  (a big drop)

What you DO on that trigger (go long = momentum/continuation, or go short =
mean-reversion/fade) is decided by the backtest's `side`, not here.
"""

from __future__ import annotations

import numpy as np


def trailing_returns(close: np.ndarray, lookback: int) -> np.ndarray:
    """r[t] = close[t] / close[t - lookback] - 1, NaN where undefined."""
    out = np.full(close.shape, np.nan, dtype=float)
    if len(close) > lookback:
        prev = close[:-lookback]
        cur = close[lookback:]
        with np.errstate(divide="ignore", invalid="ignore"):
            out[lookback:] = np.where(prev > 0, cur / prev - 1.0, np.nan)
    return out


def signal_indices(
    close: np.ndarray,
    lookback: int = 15,
    threshold: float = 0.30,
    direction: str = "up",
) -> np.ndarray:
    """Indices t where the trailing-return trigger fires on close[t]."""
    tr = trailing_returns(close, lookback)
    if direction == "up":
        mask = tr >= threshold
    elif direction == "down":
        mask = tr <= -threshold
    else:
        raise ValueError("direction must be 'up' or 'down'")
    mask &= ~np.isnan(tr)
    return np.nonzero(mask)[0]
