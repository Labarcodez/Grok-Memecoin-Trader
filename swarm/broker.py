"""Paper broker: simulated fills with an explicit, conservative cost model. NOTHING HERE TOUCHES A REAL ACCOUNT.

Execution model
---------------
* pump.fun bonding curve (constant product on the virtual reserves). Buying ``n`` SOL of tokens into a pool with virtual SOL
  reserve ``v`` pays an average price of ``spot * (1 + n / v)`` exactly; selling ``n`` SOL-worth returns ``n / (1 + n / v)``.
  (``impact="linear"`` reproduces the offline simulator's first-order approximation for apples-to-apples checks.)
* After migration the token trades on a constant-product DEX pool whose quote reserve is half the pool liquidity.
* Fees are charged on notional on both sides, plus a fixed priority tip per transaction (SOL), which is what makes small
  positions expensive. All numbers come from ``mememl.config.COSTS`` so the swarm and the offline research use one model.
* Not modelled (all of them make real fills *worse* than simulated): MEV / sniper competition, sandwiching, failed
  transactions, intra-bar adverse selection, partial fills, RPC lag. Treat paper results as an upper bound.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from mememl import config as C


@dataclass
class Fill:
    order_id: str
    case: str
    mint: str
    side: str
    price: float          # effective average SOL per token paid / received (after impact, before fees)
    spot: float           # observed price used
    qty: float
    usd: float            # gross notional in USD
    fee_usd: float
    tip_usd: float
    impact_bps: float
    t: float
    venue: str
    net_usd: float        # cash change: negative for buys (incl. fees+tip), positive for sells (after fees+tip)
    reason: str = ""


@dataclass
class Position:
    case: str
    mint: str
    symbol: str
    opened_t: float
    qty: float
    entry_price: float         # effective average entry price (SOL / token)
    entry_spot: float
    cost_usd: float            # total cash spent to open, incl. fees + tip
    stop_pct: float
    peak_price: float
    venue: str
    meta: dict = field(default_factory=dict)
    notional_sol: float = 0.0  # SOL notional of the entry (the offline simulator charges exit impact on this)
    realized_usd: float = 0.0  # cash received from partial sells so far (net)
    qty0: float = 0.0
    fills: list = field(default_factory=list)


class InsufficientCash(RuntimeError):
    pass


class PaperBroker:
    def __init__(self, start_usd: float = 200.0, sol_usd: float = 60.0, impact: str = "cp", costs: C.Costs | None = None,
                 dex_fee_bps: float = 35.0):
        if impact not in ("cp", "linear"):
            raise ValueError("impact must be 'cp' or 'linear'")  # 'linear' = offline simulator's first-order model (parity checks)
        self.start_usd = float(start_usd)
        self.cash = float(start_usd)
        self.sol_usd = float(sol_usd)
        self.impact = impact
        self.costs = costs or C.COSTS
        self.dex_fee_bps = dex_fee_bps
        self.positions: dict[str, Position] = {}      # key: case id
        self.fills: list[Fill] = []
        self.closed: list[dict] = []
        self._oid = 0

    # ---- cost helpers -------------------------------------------------------------------------
    def _fee(self, venue: str) -> float:
        return (self.costs.fee_bps if venue == "curve" else self.dex_fee_bps) / 1e4

    def _tip_usd(self) -> float:
        return self.costs.tip_sol * self.sol_usd

    def _reserve_sol(self, v_reserve: float, venue: str) -> float:
        # curve: v_reserve is already SOL. dex: TokenState.v_reserve returns USD half-liquidity
        return max(v_reserve if venue == "curve" else v_reserve / self.sol_usd, 1.0)

    def _avg_buy(self, spot: float, n_sol: float, v: float) -> float:
        return spot * (1 + n_sol / v)

    def _avg_sell(self, spot: float, n_sol: float, v: float, entry_sol: float | None = None) -> float:
        if self.impact == "linear":  # offline-simulator convention: impact = entry notional / reserve
            return spot * (1 - (entry_sol if entry_sol is not None else n_sol) / v)
        return spot * 1 / (1 + n_sol / v)

    # ---- orders -------------------------------------------------------------------------------
    def next_id(self) -> str:
        self._oid += 1
        return f"o{self._oid:06d}"

    def buy(self, case: str, mint: str, symbol: str, usd_budget: float, spot: float, v_reserve: float, t: float, *,
            stop_pct: float, venue: str = "curve", reason: str = "entry", meta: dict | None = None) -> Fill:
        tip = self._tip_usd()
        fee = self._fee(venue)
        if usd_budget > self.cash + 1e-9:
            raise InsufficientCash(f"need ${usd_budget:.2f}, have ${self.cash:.2f}")
        if not (spot > 0) or usd_budget <= tip:
            raise ValueError("bad buy: non-positive price or budget below the tip")
        notional = (usd_budget - tip) / (1 + fee)
        n_sol = notional / self.sol_usd
        v = self._reserve_sol(v_reserve, venue)
        avg = self._avg_buy(spot, n_sol, v)
        qty = n_sol / avg
        fee_usd = notional * fee
        self.cash -= usd_budget
        f = Fill(self.next_id(), case, mint, "buy", avg, spot, qty, notional, fee_usd, tip, 1e4 * (avg / spot - 1), t, venue,
                 -usd_budget, reason)
        self.fills.append(f)
        pos = self.positions.get(case)
        if pos is None:
            self.positions[case] = Position(case, mint, symbol, t, qty, avg, spot, usd_budget, stop_pct, spot, venue,
                                            meta or {}, n_sol, 0.0, qty, [f])
        else:  # add to position (not used by the default policy; kept for completeness)
            tot = pos.qty + qty
            pos.entry_price = (pos.entry_price * pos.qty + avg * qty) / tot
            pos.qty, pos.qty0, pos.cost_usd = tot, pos.qty0 + qty, pos.cost_usd + usd_budget
            pos.notional_sol += n_sol
            pos.fills.append(f)
        return f

    def sell(self, case: str, fraction: float, spot: float, v_reserve: float, t: float, *, venue: str | None = None,
             reason: str = "exit") -> Fill:
        pos = self.positions[case]
        venue = venue or pos.venue
        fraction = min(max(fraction, 0.0), 1.0)
        qty = pos.qty * fraction if fraction < 0.999999 else pos.qty
        tip = self._tip_usd()
        fee = self._fee(venue)
        v = self._reserve_sol(v_reserve, venue)
        n_sol_spot = qty * spot
        avg = self._avg_sell(spot, n_sol_spot, v, pos.notional_sol * (qty / pos.qty0) if pos.qty0 else None)
        gross_sol = qty * avg
        gross_usd = gross_sol * self.sol_usd
        fee_usd = gross_usd * fee
        net = gross_usd - fee_usd - tip
        self.cash += net
        f = Fill(self.next_id(), case, pos.mint, "sell", avg, spot, qty, gross_usd, fee_usd, tip, 1e4 * (1 - avg / spot), t,
                 venue, net, reason)
        self.fills.append(f)
        pos.fills.append(f)
        pos.realized_usd += net
        pos.qty -= qty
        if pos.qty <= pos.qty0 * 1e-9:
            self._close(pos, t, reason)
        return f

    def _close(self, pos: Position, t: float, reason: str) -> None:
        pnl = pos.realized_usd - pos.cost_usd
        self.closed.append({"case": pos.case, "mint": pos.mint, "symbol": pos.symbol, "opened_t": pos.opened_t, "closed_t": t,
                            "cost_usd": pos.cost_usd, "proceeds_usd": pos.realized_usd, "pnl_usd": pnl,
                            "ret_net": pnl / pos.cost_usd, "reason": reason, "hold_s": t - pos.opened_t, "meta": pos.meta,
                            "entry_price": pos.entry_price, "exit_price": pos.fills[-1].price})
        del self.positions[pos.case]

    def refill(self, usd: float) -> None:
        """Start a new paper life: add ``usd`` of fresh paper capital. ``start_usd`` grows with it so lifetime PnL stays equity - start_usd."""
        self.cash += usd
        self.start_usd += usd

    # ---- accounting ---------------------------------------------------------------------------
    def mark(self, pos: Position, price: float) -> float:
        """Liquidation-free mark: qty * spot * SOL/USD (impact not applied; shown separately by the dashboard)."""
        return pos.qty * price * self.sol_usd

    def equity(self, marks: dict[str, float]) -> float:
        """Cash plus open positions at the given spot prices (keyed by mint). Missing marks fall back to entry price."""
        e = self.cash
        for p in self.positions.values():
            e += self.mark(p, marks.get(p.mint, p.entry_spot))
        return e

    def exposure_usd(self, marks: dict[str, float]) -> float:
        return sum(self.mark(p, marks.get(p.mint, p.entry_spot)) for p in self.positions.values())
