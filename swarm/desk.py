"""Assembles the desk: one context, one bus, fifteen agents wired in a fixed order."""
from __future__ import annotations

import copy
from pathlib import Path

import swarm
from swarm import risk
from swarm.agents.apollo import Apollo
from swarm.agents.darwin import Darwin
from swarm.agents.sage import Sage
from swarm.agents.atlas import Atlas
from swarm.agents.evolve import Evolve
from swarm.agents.friday import Friday
from swarm.agents.homer import Homer
from swarm.agents.jarvis import Jarvis
from swarm.agents.karen import Karen
from swarm.agents.mercury import Mercury
from swarm.agents.oracle import Oracle
from swarm.agents.sentinel import Sentinel
from swarm.agents.specter import Specter
from swarm.agents.veronica import Veronica
from swarm.agents.warden import Warden
from swarm.broker import PaperBroker
from swarm.bus import Bus
from swarm.clock import SimClock, WallClock
from swarm.context import Ctx
from swarm.market import MarketState
from swarm.policy import PolicyStore, apply_profile

BAR_ORDER = ["A.P.O.L.L.O", "M.E.R.C.U.R.Y", "F.R.I.D.A.Y", "J.A.R.V.I.S"]     # per-bar dispatch: fill first, then manage exits, then scan


def build_desk(*, mode: str = "replay", data_dir: str | Path = "data", sol_usd: float = 60.0, start_usd: float | None = None,
               policy_path: str | Path | None = None, parity: bool = False, llm=None, log_bus: bool = True, strict: bool = True,
               t0: float = 0.0, profile: str = "explore", sage_prior: str | Path | None = None, seed: int = 7):
    data_dir = Path(data_dir)
    clock = SimClock(t0) if mode == "replay" else WallClock()
    store = PolicyStore(policy_path, data_dir / "policy_history.jsonl" if policy_path else None)
    if store.policy.get("profile") != profile:
        store.policy = apply_profile(store.policy, profile)
    if parity:
        store.policy = _parity_policy(store.policy, sol_usd)
    start = start_usd if start_usd is not None else store.policy["sleeve_start_usd"]
    broker = PaperBroker(start_usd=start, sol_usd=sol_usd, impact="linear" if parity else "cp")
    bus = Bus(clock, data_dir / "bus.jsonl" if log_bus else None, strict=strict)
    ctx = Ctx(clock, bus, MarketState(), broker, store, data_dir, llm=llm, mode=mode, seed=seed)
    ctx.market.sol_usd = sol_usd
    ctx.flags["parity"] = parity
    for cls in (Friday, Homer, Oracle, Sentinel, Specter):
        cls(ctx)
    Sage(ctx, prior=sage_prior)
    for cls in (Veronica, Karen, Apollo, Mercury, Warden, Evolve, Atlas, Darwin):
        cls(ctx)
    Jarvis(ctx, state_path=data_dir / "state.json")
    # restore learned recalibrations persisted in the policy
    for T, rc in (store.policy.get("model", {}).get("recal") or {}).items():
        if rc:
            ctx.agents["O.R.A.C.L.E"].recal[int(T)] = rc
    return ctx


def _parity_policy(pol: dict, sol_usd: float) -> dict:
    """Research configuration: buy every eligible standard-curve launch with the offline simulator's fixed position, no limits.
    Used only to check that the swarm engine reproduces the offline evaluation; never used for trading."""
    p = copy.deepcopy(pol)
    big = 1e12
    p["sleeve_start_usd"] = big
    lim = p["limits"]
    lim.update({"max_positions": 10**9, "per_trade_notional_frac": big, "per_trade_risk_frac": big, "open_notional_frac": big,
                "open_risk_frac": big, "min_notional_usd": 0.0, "daily_loss_halt_frac": None, "drawdown_halt_frac": None,
                "max_open_per_creator": 10**9, "max_open_per_category": 10**9, "scale_full_until": 10**9,
                "fixed_size_usd": risk.fixed_size_matching_offline(sol_usd)})
    ent = p["entry"]["launch"]
    ent.update({"min_p_grad": {"120": 0.0, "300": 0.0}, "max_anomaly": 10.0, "max_copycat_sim": 10.0, "reject_degraded": False})
    p["redteam"] = {"enabled": False}
    p["learner"]["enabled"] = False
    p["affect"]["enabled"] = False
    p["ledger"]["enabled"] = False
    p["lives"]["enabled"] = False
    p["discipline"]["bench_when_negative"] = False
    return p
