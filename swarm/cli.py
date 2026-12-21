"""Command line for the desk.

  python -m swarm.cli doctor                      check models, data and the live APIs
  python -m swarm.cli run --minutes 330           live PAPER trading loop (resumes from data/checkpoint.pkl)
  python -m swarm.cli replay --limit 3000         historical replay of the held-out launches (needs the training corpus)
  python -m swarm.cli status                      one-screen summary of data/state.json

Everything is paper. The loop has no wallet, no key and no order endpoint.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _llm():
    from swarm.llm import LLM
    return LLM.from_env()


def cmd_doctor(a) -> int:
    ok = True

    def line(name, good, detail=""):
        nonlocal ok
        ok &= bool(good)
        print(f"  [{'ok' if good else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    print("swarm doctor")
    import swarm
    from mememl.integration.scorer import Scorer
    line("ml package", True, str(swarm.ML))
    try:
        sc = Scorer(swarm.ML / "models")
        names = sorted(p.name for p in (swarm.ML / "models").iterdir() if (p / "bundle.json").exists())
        line("models", len(names) >= 4, f"{len(names)} bundles")
        del sc
    except Exception as e:  # noqa: BLE001
        line("models", False, str(e))
    for f in ("ref_stats.json", "narrative_stats.json", "curve_map.json"):
        line(f, (swarm.ML / "models" / f).exists())
    line("headline report", (swarm.ML / "reports" / "headline.json").exists())
    pol = ROOT / "data" / "policy.json"
    line("policy file", True, "defaults" if not pol.exists() else str(pol))
    llm = _llm()
    line("LLM layer", True, "enabled (" + llm.model + ")" if llm.enabled else "off (rules-only; set SWARM_LLM_MODEL and XAI_API_KEY to enable)")
    from swarm.providers.live import LiveFeed
    feed = LiveFeed()
    try:
        pools = feed.new_pump_pools(1)
        line("GeckoTerminal new pools", len(pools) > 0, f"{len(pools)} pump.fun pools, SOL ${feed.sol_usd or 0:,.2f}")
        if pools:
            g = feed.graduation([pools[0]["token"]])
            line("DexScreener lookup", bool(g))
            line("RugCheck summary", feed.rugcheck(pools[0]["token"]) is not None)
    except Exception as e:  # noqa: BLE001
        line("live APIs", False, f"{type(e).__name__}: {e}")
    print("all good" if ok else "problems found")
    return 0 if ok else 1


def cmd_run(a) -> int:
    from swarm import checkpoint
    from swarm.desk import BAR_ORDER, build_desk
    from swarm.live import LiveEngine
    from swarm.providers.live import LiveFeed
    data = Path(a.data)
    data.mkdir(parents=True, exist_ok=True)
    pol = data / "policy.json"
    feed = LiveFeed()
    ctx = build_desk(mode="live", data_dir=data, sol_usd=60.0, policy_path=pol if pol.exists() else None, llm=_llm(), log_bus=True)
    if not pol.exists():
        ctx.policy.path = pol
        ctx.policy.history = data / "policy_history.jsonl"
        ctx.policy.save()
    eng = LiveEngine(ctx, feed, BAR_ORDER, max_ohlcv_per_step=a.ohlcv_per_step)
    ck = data / "checkpoint.pkl"
    if not a.fresh:
        info = checkpoint.load(ctx, eng, ck)
        if info:
            print("resumed:", info if "error" not in info else f"checkpoint unreadable ({info['error']}), starting fresh")
    jarvis = ctx.agents["J.A.R.V.I.S"]
    ctx.agents["J.A.R.V.I.S"].label = "LIVE · paper"
    end = time.time() + a.minutes * 60 if a.minutes else float("inf")
    last_ck = time.time()
    print(f"paper desk running; {a.minutes or 'unlimited'} min; interval {a.interval}s; data in {data}")
    try:
        while time.time() < end:
            st = eng.step()
            jarvis.write()
            if time.time() - last_ck > 120:
                checkpoint.save(ctx, eng, ck)
                last_ck = time.time()
            if a.verbose:
                print(time.strftime("%H:%M:%S"), dict(ctx.funnel), "open", len(ctx.broker.positions), "closed", len(ctx.broker.closed),
                      "eq", round(ctx.equity(), 2), st.get("last_error", ""), flush=True)
            time.sleep(max(1.0, a.interval - st.get("last_step_s", 0)))
    except KeyboardInterrupt:
        print("stopping")
    finally:
        jarvis.write()
        checkpoint.save(ctx, eng, ck)
    return 0


def cmd_replay(a) -> int:
    from swarm.desk import BAR_ORDER, build_desk
    from swarm.engine import ReplayEngine
    from swarm.providers.corpus import CorpusSource
    src = CorpusSource(split=a.split, limit=a.limit or None, sample=a.sample)
    out = Path(a.data)
    out.mkdir(parents=True, exist_ok=True)
    ctx = build_desk(mode="replay", data_dir=out, sol_usd=60.0, parity=a.parity, llm=None, log_bus=True, t0=src.t0 - 5)
    j = ctx.agents["J.A.R.V.I.S"]
    j.label = f"REPLAY · {a.split} block"
    if a.frames:
        j.frames_dir, j.frame_every_s = out, a.frames
    eng = ReplayEngine(ctx, src, BAR_ORDER, on_progress=lambda e, s: print(f"  {e.n_events} events, {s:.0f}s", flush=True), jarvis=j)
    r = eng.run()
    j.write()
    w = ctx.agents["W.A.R.D.E.N"].summary
    print(json.dumps({"run": r, "trades": len(ctx.broker.closed), "verdict": w.get("status"), "mean_ret": w.get("mean_ret"),
                      "ci": [w.get("ci_lo"), w.get("ci_hi")]}, indent=1, default=float))
    return 0


def cmd_status(a) -> int:
    p = Path(a.data) / "state.json"
    if not p.exists():
        print("no state yet:", p)
        return 1
    s = json.loads(p.read_text())
    m, b, e = s.get("meta", {}), s.get("balance", {}), s.get("edge", {})
    gen = m.get("generated_at")
    when = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(gen)) if gen else "never"
    print(f"{m.get('label')} | updated {when} | policy {m.get('policy_version')}")
    print(f"balance ${b.get('equity_usd', 0):,.2f} from ${b.get('start_usd', 0):,.2f}  ({b.get('wins', 0)}W/{b.get('losses', 0)}L)")
    print(f"edge verdict: {e.get('status')} - {'; '.join(e.get('reasons', []))}")
    return 0


def main(argv=None) -> int:
    sys.path.insert(0, str(ROOT))
    import swarm  # noqa: F401
    ap = argparse.ArgumentParser(prog="swarm", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    r = sub.add_parser("run")
    r.add_argument("--minutes", type=float, default=0, help="stop after this long (0 = until interrupted)")
    r.add_argument("--interval", type=float, default=20.0, help="seconds between polling passes")
    r.add_argument("--ohlcv-per-step", type=int, default=5, help="candle fetches per pass (API budget)")
    r.add_argument("--data", default=str(ROOT / "data"))
    r.add_argument("--fresh", action="store_true", help="ignore any checkpoint")
    r.add_argument("--verbose", action="store_true")
    r.set_defaults(fn=cmd_run)
    p = sub.add_parser("replay")
    p.add_argument("--split", default="test")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--sample", type=float, default=None)
    p.add_argument("--parity", action="store_true", help="research config that mirrors the offline simulator (never for trading)")
    p.add_argument("--frames", type=float, default=0.0, help="record a dashboard frame every N simulated seconds")
    p.add_argument("--data", default=str(ROOT / "data" / "replay"))
    p.set_defaults(fn=cmd_replay)
    s = sub.add_parser("status")
    s.add_argument("--data", default=str(ROOT / "data"))
    s.set_defaults(fn=cmd_status)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
