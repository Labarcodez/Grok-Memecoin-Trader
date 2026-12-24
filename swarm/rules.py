"""Exit rules and a path simulator that share ONE implementation with the live M.E.R.C.U.R.Y agent.

``exit_reason`` is the single place the rule order lives (curve exit -> trailing pullback -> hard stop -> time stop), mirroring
``mememl.sim``. M.E.R.C.U.R.Y calls it once per closed bar in the event-driven swarm; ``simulate_path`` calls it over a stored
path so A.T.L.A.S can answer "what would this other rule have done on every candidate we saw?" with exactly the code that
trades. ``tests/test_rules.py`` checks ``simulate_path`` against the offline simulator.
"""
from __future__ import annotations

import numpy as np

from mememl import config as C


def exit_reason(rule: dict, *, price: float, peak: float, entry_price: float, curve: float, end_s: float, entry_s: float) -> str | None:
    if curve >= rule["curve_exit_pct"]:
        return "curve_exit"
    if rule.get("take_profit") and price >= entry_price * rule["take_profit"]:     # off in the desk's policy; the shadow test uses it
        return "take_profit"
    if price <= peak * (1 - rule["trail_pullback"]):
        return "trail_stop"
    if price <= entry_price * (1 - rule["hard_stop"]):
        return "hard_stop"
    if end_s - entry_s >= rule["max_hold_min"] * 60:
        return "time_stop"
    return None


def trade_return(p_in: float, p_out: float, v_in: float, v_out: float, position_sol: float, fee_bps: float, tip_sol: float,
                 impact: str = "linear") -> float:
    """Net return of one round trip with the same cost model as ``mememl.sim._costs_ret`` (linear impact)."""
    fee = fee_bps / 1e4
    v_in = v_in if np.isfinite(v_in) and v_in > 1.0 else 30.0
    v_out = v_out if np.isfinite(v_out) and v_out > 1.0 else 30.0
    imp_in, imp_out = position_sol / v_in, position_sol / v_out
    gross = (p_out / p_in) * (1 - imp_out - fee) / (1 + imp_in + fee)
    return gross - 1 - 2 * tip_sol / position_sol


def simulate_path(rule: dict, offs, closes, curves, vsols, T: int, *, s2g: float = np.inf, grad: bool = False,
                  post: tuple | None = None, latency_s: int = 60) -> tuple[float, str, float]:
    """Return (net_return, exit_reason, hold_minutes) for entering at T + latency under ``rule``. Same logic as mememl.sim."""
    pos_sol, fee_bps, tip = C.COSTS.position_sol, C.COSTS.fee_bps, C.COSTS.tip_sol
    offs = np.asarray(offs, dtype=float)
    closes = np.asarray(closes, dtype=float)
    curves = np.asarray(curves, dtype=float)
    vsols = np.asarray(vsols, dtype=float)
    ends = offs + 60
    entry_t = T + latency_s
    ref = np.where(ends <= entry_t)[0]
    if len(ref) == 0:
        return float("nan"), "no_ref", 0.0
    r = ref[-1]
    p_in, v_in = closes[r], vsols[r]
    if grad and s2g <= entry_t:
        return trade_return(p_in, p_in, v_in, v_in, pos_sol, fee_bps, tip), "grad_in_latency", 0.0

    def fill(t_end: float):
        k = max(int(np.searchsorted(ends, t_end, side="right")) - 1, 0)
        p, v = closes[k], vsols[k]
        if grad and post is not None and t_end > max(ends[k], s2g):
            sg, px = post
            p = p * float(np.interp(t_end - s2g, sg, px) / px[0])
        return p, v

    peak = p_in
    last_end = max(ends[r], entry_t)
    after = np.where(ends > entry_t)[0]
    for i in after:
        end = ends[i]
        if offs[i] - last_end >= rule["dead_tape_min"] * 60:
            return trade_return(p_in, closes[i - 1], v_in, vsols[i - 1], pos_sol, fee_bps, tip), "dead_tape", (last_end - entry_t) / 60
        p = closes[i]
        peak = max(peak, p)
        why = exit_reason(rule, price=p, peak=peak, entry_price=p_in, curve=curves[i], end_s=end, entry_s=entry_t)
        if why:
            t_fill = end + latency_s
            p_out, v_out = fill(t_fill)
            return trade_return(p_in, p_out, v_in, v_out, pos_sol, fee_bps, tip), why, (t_fill - entry_t) / 60
        last_end = end
    t_fill = (ends[after[-1]] if len(after) else ends[r]) + latency_s
    p_out, v_out = fill(t_fill)
    return trade_return(p_in, p_out, v_in, v_out, pos_sol, fee_bps, tip), "no_more_bars", (t_fill - entry_t) / 60
