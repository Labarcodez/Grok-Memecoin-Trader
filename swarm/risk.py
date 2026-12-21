"""Position sizing and portfolio / circuit-breaker checks. Pure functions over a policy dict and the current book, so V.E.R.O.N.I.C.A
(live) and the tests use exactly the same arithmetic."""
from __future__ import annotations

from mememl import config as C


def size_usd(policy: dict, equity: float, n_open: int) -> float:
    """Dollar budget for one new position: the smaller of the per-trade notional cap and the per-trade risk cap divided by the
    stop distance, scaled down linearly once more than ``scale_full_until`` positions are open."""
    lim, ex = policy["limits"], policy["exit"]
    if lim.get("fixed_size_usd"):
        return float(lim["fixed_size_usd"])
    by_notional = lim["per_trade_notional_frac"] * equity
    by_risk = lim["per_trade_risk_frac"] * equity / max(ex["hard_stop"], 1e-6)
    base = min(by_notional, by_risk)
    full, mx = lim["scale_full_until"], lim["max_positions"]
    if n_open > full:
        base *= max(0.0, (mx - n_open) / max(mx - full, 1))
    return float(base)


def portfolio_check(policy: dict, *, equity: float, cash: float, open_positions: list[dict], size: float, creator: object,
                    category: str, day_start_equity: float, peak_equity: float) -> list[str]:
    """Return the list of reasons a new position of ``size`` USD must be refused (empty = allowed)."""
    lim, ex = policy["limits"], policy["exit"]
    why: list[str] = []
    if len(open_positions) >= lim["max_positions"]:
        why.append(f"{len(open_positions)} positions open (max {lim['max_positions']})")
    if size < lim["min_notional_usd"]:
        why.append(f"size ${size:.2f} below the ${lim['min_notional_usd']:.0f} minimum")
    if size > cash + 1e-9:
        why.append(f"needs ${size:.2f}, cash ${cash:.2f}")
    exposure = sum(p["value_usd"] for p in open_positions)
    if exposure + size > lim["open_notional_frac"] * equity + 1e-9:
        why.append(f"open exposure would exceed {lim['open_notional_frac']:.0%} of equity")
    risk = (exposure + size) * ex["hard_stop"]
    if risk > lim["open_risk_frac"] * equity + 1e-9:
        why.append(f"open risk would exceed {lim['open_risk_frac']:.0%} of equity")
    if creator is not None and sum(1 for p in open_positions if p.get("creator") == creator) >= lim["max_open_per_creator"]:
        why.append("already holding a token from this creator")
    if sum(1 for p in open_positions if p.get("category") == category) >= lim["max_open_per_category"] and category != "other":
        why.append(f"already {lim['max_open_per_category']} open in category '{category}'")
    if lim.get("daily_loss_halt_frac") and day_start_equity > 0 and (equity / day_start_equity - 1) <= -lim["daily_loss_halt_frac"]:
        why.append(f"daily loss halt ({equity / day_start_equity - 1:.1%} today)")
    if lim.get("drawdown_halt_frac") and peak_equity > 0 and (equity / peak_equity - 1) <= -lim["drawdown_halt_frac"]:
        why.append(f"drawdown halt ({equity / peak_equity - 1:.1%} from peak)")
    return why


def fixed_size_matching_offline(sol_usd: float) -> float:
    """USD budget for which the notional after fee and tip equals the offline simulator's position (0.25 SOL)."""
    c = C.COSTS
    return (c.position_sol * (1 + c.fee_bps / 1e4) + c.tip_sol) * sol_usd
