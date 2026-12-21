"""Live (candle-compatible) launch features computed with numpy from the bars a token has *already closed*.

This must equal ``mememl.data.launch._features_sql`` (the SQL the models were trained with); ``tests/test_features.py``
checks the two against each other on real corpus tokens, because train/serve skew is the usual silent killer of adaptive
trading models. Only bars with ``off + 60 <= T`` are used, so a decision "as of T" can never see later data.
"""
from __future__ import annotations

import numpy as np

from swarm import market  # noqa: F401  (keeps the import graph explicit)

LIVE_FEATURES = ["n_bars", "minutes_since_last_bar", "vol_total", "vol_last", "vol_prev", "vol_accel", "ret_total", "ret_last",
                 "ret_max_up", "drawdown_from_high", "range_mean", "mcap_last", "mcap_growth", "curve_last", "curve_first",
                 "curve_slope", "curve_over100"]
EXTRA_FEATURES = ["trades_total", "trades_last", "buy_ratio_count", "buy_pressure_vol", "net_flow_sol", "largest_buy_sol",
                  "largest_sell_sol", "wallets_max", "wallets_sum"]


def launch_features(b: dict[str, np.ndarray], T: int) -> dict | None:
    """Features at decision time T from bar arrays (``off`` etc.). Returns None if no bar has closed by T."""
    off = np.asarray(b["off"], dtype=float)
    m = off + 60 <= T
    if not m.any():
        return None
    g = lambda c: np.asarray(b[c], dtype=float)[m]
    off = off[m]
    vol = g("buy_volume_sol") + g("sell_volume_sol")
    po, ph, pl, pc = g("price_open"), g("price_high"), g("price_low"), g("price_close")
    mcap, curve = g("mcap"), g("curve")
    i_first, i_last = int(np.argmin(off)), int(np.argmax(off))
    end = off + 60
    vol_last = float(vol[end > T - 120].sum())
    vol_prev = float(vol[(end <= T - 120) & (end > T - 240)].sum())
    p_first, p_last, p_high = po[i_first], pc[i_last], ph.max()
    c_first, c_last = curve[i_first], curve[i_last]
    out = {
        "n_bars": int(m.sum()),
        "minutes_since_last_bar": (T - (off.max() + 60)) / 60.0,
        "vol_total": float(vol.sum()), "vol_last": vol_last, "vol_prev": vol_prev,
        "vol_accel": vol_last / (vol_prev + 0.01),
        "ret_total": p_last / p_first - 1, "ret_last": pc[i_last] / po[i_last] - 1, "ret_max_up": p_high / p_first - 1,
        "drawdown_from_high": p_last / p_high - 1,
        "range_mean": float(np.mean((ph - pl) / po)),
        "mcap_last": mcap[i_last], "mcap_growth": mcap[i_last] / mcap[i_first],
        "curve_last": min(c_last, 100.0), "curve_first": min(c_first, 100.0),
        "curve_slope": (c_last - c_first) / max((off.max() - off.min()) / 60.0, 1.0),  # raw (unclipped) like the SQL
        "curve_over100": int(c_last > 100),
    }
    return {k: (float(v) if not isinstance(v, int) else v) for k, v in out.items()}
