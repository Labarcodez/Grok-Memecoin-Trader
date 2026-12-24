"""Command line for the desk.

  python -m swarm.cli doctor                      check models, data and the live APIs
  python -m swarm.cli run --minutes 330           live PAPER trading loop (resumes from data/checkpoint.pkl)
  python -m swarm.cli replay --limit 3000         historical replay of the held-out launches (needs the training corpus)
  python -m swarm.cli pretrain                    replay the validation block to warm up S.A.G.E's prior (ml/models/sage_prior.json)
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
    from swarm import secrets
    from swarm.llm import LLM
    for var in ("ANTHROPIC_API_KEY", "XAI_API_KEY", "SWARM_LLM_API_KEY"):
        secrets.register(os.environ.get(var))
    return LLM.from_env()


def _prior_path(a) -> Path | None:
    """--sage-prior wins, then SWARM_SAGE_PRIOR, then the shipped ml/models/sage_prior.json if it exists. 'none' means start blank."""
    import swarm
    if getattr(a, "sage_prior", None):
        return None if a.sage_prior.lower() == "none" else Path(a.sage_prior)
    env = os.environ.get("SWARM_SAGE_PRIOR")
    if env:
        return Path(env)
    pth = swarm.ML / "models" / "sage_prior.json"
    return pth if pth.exists() else None


def _make_feed(mode: str, data: Path):
    """auto: Helius when a key is available locally (env or helius.env / .env), otherwise the keyless GeckoTerminal feed.
    Returns (feed, name). The key is read, registered for scrubbing and never printed."""
    from swarm import secrets
    from swarm.providers.live import LiveFeed
    secrets.load_local_env([data.parent, Path.cwd().parent])
    key = secrets.helius_key()
    if mode == "gecko" or (mode == "auto" and not key):
        return LiveFeed(), "geckoterminal"
    if not key:
        sys.exit("--feed helius needs a Helius key: set HELIUS_API_KEY (or put HELIUS_API_KEY=... in a local helius.env or .env file)")
    from swarm.providers.helius import FallbackFeed, HeliusFeed
    return FallbackFeed(HeliusFeed(key, usage_path=data / "helius_usage.json"), LiveFeed()), "helius"


def _summary(ctx, run: dict | None = None) -> dict:
    """Everything the A/B comparison needs, from the finished desk (all numbers come from the paper broker and the agents' own books)."""
    import numpy as np
    br = ctx.broker
    rets = [float(c["ret_net"]) for c in br.closed]
    w = ctx.agents["W.A.R.D.E.N"].summary
    sg, dw = ctx.agents.get("S.A.G.E"), ctx.agents.get("D.A.R.W.I.N")
    out = {"profile": ctx.policy.policy.get("profile"), "policy_version": ctx.policy.version, "trades": len(rets),
           "mean_net": float(np.mean(rets)) if rets else None, "median_net": float(np.median(rets)) if rets else None,
           "win_rate": float(np.mean([r > 0 for r in rets])) if rets else None,
           "total_pnl_usd": round(ctx.equity() - br.start_usd, 2), "equity_usd": round(ctx.equity(), 2), "start_usd_incl_refills": round(br.start_usd, 2),
           "edge_verdict": w.get("status"), "edge_ci": [w.get("ci_lo"), w.get("ci_hi")], "edge_mean": w.get("mean_ret"), "funnel": dict(ctx.funnel),
           "bus_dropped": getattr(ctx.bus, "dropped", None)}
    if run:
        out["run"] = run
    if sg is not None:
        sn = sg.snapshot()
        out["sage"] = {"decisions": sn["decisions"], "n_labels": sn["n_labels"], "trades": sn["trades"], "skill_vs_naive": sn["skill_vs_naive"]}
    if dw is not None:
        sn = dw.snapshot()
        out["lives"] = [{k: v for k, v in x.items() if k in ("life", "trades", "start_usd", "end_usd", "pnl_usd", "peak_usd")} for x in sn["lives"]]
        out["n_lives"] = sn["life"]
        out["benched_now"] = [r["agent"] for r in sn["ledger"] if r["benched"]]
        out["bench_events"] = sum(1 for e in dw.ledger.events if e["event"] == "benched")
        out["mood_end"] = sn["affect"]
    return out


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
    line("LLM layer", True, "enabled (" + llm.model + ")" if llm.enabled else "off (rules-only; see swarm/llm.py: put SWARM_LLM_MODEL and a key in llm.env to enable)")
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
    from swarm import secrets
    secrets.load_local_env()
    key = secrets.helius_key()
    if not key:
        print("  [--] Helius on-chain feed: no key configured, the desk uses GeckoTerminal (put HELIUS_API_KEY=... in a local helius.env to enable)")
    else:
        from swarm.providers.helius import HeliusFeed
        hf = HeliusFeed(key, daily_credits=2000)                     # the check itself is capped at 2,000 credits
        try:
            hf.refresh_sol()
            hf.ensure_running()
            t0 = time.time()
            while time.time() - t0 < 20 and not (hf.connected and hf.stats["creates_seen"] >= 1):
                time.sleep(0.5)
            line("Helius websocket", hf.connected, f"connected, {hf.stats['msgs']} messages" if hf.connected else secrets.scrub(hf.last_error or "no connection"))
            line("Helius launch events", hf.stats["creates_seen"] >= 1, f"{hf.stats['creates_seen']} pump.fun launches decoded in {time.time() - t0:.0f}s, "
                 f"SOL ${hf.sol_usd or 0:,.2f}, ~{hf.credits_today:.0f} credits used by this check")
        except Exception as e:  # noqa: BLE001
            line("Helius", False, secrets.scrub(f"{type(e).__name__}: {e}"))
        finally:
            hf.close()
    print("all good" if ok else "problems found")
    return 0 if ok else 1


def _keep_running_when_clicked() -> None:
    """Windows pauses a program while text is selected in its console window, so one stray click froze the desk. Turn that off."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        handle, mode = k.GetStdHandle(-10), ctypes.c_uint32()
        if k.GetConsoleMode(handle, ctypes.byref(mode)):
            k.SetConsoleMode(handle, (mode.value & ~0x0040) | 0x0080)      # clear "quick edit", set "extended flags"
    except (OSError, AttributeError):
        pass


def cmd_run(a) -> int:
    import swarm
    from swarm import checkpoint
    from swarm.desk import BAR_ORDER, build_desk
    from swarm.live import LiveEngine
    _keep_running_when_clicked()
    data = Path(a.data)
    data.mkdir(parents=True, exist_ok=True)
    pol = data / "policy.json"
    feed, feed_name = _make_feed(a.feed, data)
    if a.interval is None:
        a.interval = 4.0 if feed_name == "helius" else 20.0
    ctx = build_desk(mode="live", data_dir=data, sol_usd=60.0, policy_path=pol if pol.exists() else None, llm=_llm(), log_bus=True,
                     profile=a.profile, sage_prior=_prior_path(a), seed=a.seed)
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
    scalp = swarm.ML / "models" / "scalp_T60"
    if feed_name == "helius" and (scalp / "model.txt").exists():       # needs exact launch-second bars
        from swarm.shadow import ShadowScalp
        eng.shadow = jarvis.shadow = ShadowScalp(eng, scalp, data)
        print("shadow paper test on: 1-minute quick sell (recorded apart from the desk's balance)")
    if hasattr(feed, "status"):
        jarvis.feed_status_fn = feed.status
    if hasattr(feed, "primary"):
        jarvis.quote_fn = feed.primary.snapshots      # in memory: showing new launches costs no requests
        if a.trench_every > 0:
            from swarm.providers.launchpads import LaunchpadFeed
            from swarm.trenches import TrenchDesk
            pads = LaunchpadFeed(tax_fn=feed.primary.mint_transfer_fee)
            pads.start()
            eng.trenches = jarvis.trenches = TrenchDesk(ctx, feed, data, gap_s=a.trench_every * 60.0, quote_fn=feed.fallback.dex_quotes,
                                                        llm=ctx.llm, seed=a.seed, load=not a.fresh, pads=pads)
            print(f"trench desk on: PAPER buys of new, almost-migrated and migrated coins (pump.fun, Bonk, StonkFun, Bags), at most one per "
                  f"stage every {a.trench_every:g} min "
                  "(no entry rules; it learns what to buy. --trench-every 0 turns it off)")
    elif a.trench_every > 0:
        print("trench desk off: it needs the Helius feed (put HELIUS_API_KEY in helius.env)")
    ticker = None
    if hasattr(feed, "primary"):
        from swarm.ticker import PriceTicker
        ticker = PriceTicker(ctx, feed, eng.trenches, data / "prices.json")
        ticker.start()
        print("live prices on: data/prices.json is rewritten every second for the dashboard")
    base_label = "LIVE · paper"
    jarvis.label = base_label
    end = time.time() + a.minutes * 60 if a.minutes else float("inf")
    last_ck = time.time()
    print(f"paper desk running; {a.minutes or 'unlimited'} min; interval {a.interval}s; data feed: {feed_name}; data in {data}")
    eng.error_log = data / "errors.log"
    try:
        while time.time() < end:
            st = eng.step()
            if st.get("last_error_t"):
                jarvis.errors = {"count": sum(st.get(k, 0) for k in ("step_errors", "trench_errors", "shadow_errors")),
                                 "last": st["last_error"], "t": st["last_error_t"]}
            if hasattr(feed, "mode_label"):
                jarvis.label = f"{base_label} · {feed.mode_label}"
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
        if ticker is not None:
            ticker.close()
        jarvis.write()
        checkpoint.save(ctx, eng, ck)
        if eng.trenches is not None:
            eng.trenches.save()
            if eng.trenches.pads is not None:
                eng.trenches.pads.close()
        if hasattr(feed, "close"):
            feed.close()
    return 0


def cmd_replay(a) -> int:
    from swarm.desk import BAR_ORDER, build_desk
    from swarm.engine import ReplayEngine
    from swarm.providers.corpus import CorpusSource
    src = CorpusSource(split=a.split, limit=a.limit or None, sample=a.sample)
    out = Path(a.data)
    out.mkdir(parents=True, exist_ok=True)
    ctx = build_desk(mode="replay", data_dir=out, sol_usd=60.0, parity=a.parity, llm=None, log_bus=True, t0=src.t0 - 5,
                     profile=a.profile, sage_prior=_prior_path(a), seed=a.seed)
    j = ctx.agents["J.A.R.V.I.S"]
    j.label = f"REPLAY · {a.split} block"
    if a.frames:
        j.frames_dir, j.frame_every_s = out, a.frames
    eng = ReplayEngine(ctx, src, BAR_ORDER, on_progress=lambda e, s: print(f"  {e.n_events} events, {s:.0f}s", flush=True), jarvis=j)
    r = eng.run()
    j.write()
    res = _summary(ctx, r)
    if a.export_prior:
        Path(a.export_prior).parent.mkdir(parents=True, exist_ok=True)
        Path(a.export_prior).write_text(json.dumps(ctx.agents["S.A.G.E"].to_json()))
        print("wrote S.A.G.E prior to", a.export_prior)
    if a.result:
        Path(a.result).parent.mkdir(parents=True, exist_ok=True)
        Path(a.result).write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps({k: res[k] for k in ("profile", "trades", "mean_net", "win_rate", "total_pnl_usd", "equity_usd", "edge_verdict", "edge_ci", "n_lives")
                      if k in res}, indent=1, default=float))
    return 0


def cmd_pretrain(a) -> int:
    """Warm up S.A.G.E on the validation block. The test block never sees its own labels this way, so a test replay stays honest."""
    import swarm
    a.split = "val"
    a.parity = False
    a.frames = 0.0
    a.sage_prior = a.sage_prior or "none"
    a.export_prior = a.export_prior or str(swarm.ML / "models" / "sage_prior.json")
    a.data = a.data or str(ROOT / "data" / "pretrain")
    return cmd_replay(a)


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
    sh = s.get("shadow")
    if sh:
        avg = "n/a" if sh["mean_net"] is None else f"{sh['mean_net']:+.1%}"
        print(f"shadow test ({sh['name']}): {sh['trades']} closed, {sh['open']} open, mean {avg} - {sh['verdict']}")
    return 0


def _common(sp) -> None:
    sp.add_argument("--profile", default="explore", choices=["explore", "sage", "gate", "guarded"],
                    help="explore = learner + mood + ledger + lives (default); sage = learner only; gate = v0.5 model gate, no halts; guarded = v0.5 with loss halts")
    sp.add_argument("--seed", type=int, default=7, help="seed for S.A.G.E's probe draws (the replay is deterministic for a given seed)")
    sp.add_argument("--sage-prior", default="", help="path to a learned prior, or 'none' to start blank (default: ml/models/sage_prior.json if present)")


def main(argv=None) -> int:
    sys.path.insert(0, str(ROOT))
    import swarm  # noqa: F401
    ap = argparse.ArgumentParser(prog="swarm", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    r = sub.add_parser("run")
    r.add_argument("--minutes", type=float, default=0, help="stop after this long (0 = until interrupted)")
    r.add_argument("--interval", type=float, default=None, help="seconds between passes (default 4 with the Helius feed, 20 with GeckoTerminal)")
    r.add_argument("--ohlcv-per-step", type=int, default=5, help="GeckoTerminal candle fetches per pass (API budget; the Helius feed has none)")
    r.add_argument("--feed", default="auto", choices=["auto", "helius", "gecko"],
                   help="data source: auto = Helius if a key is configured locally, else GeckoTerminal; GeckoTerminal is also the automatic fallback")
    r.add_argument("--data", default=str(ROOT / "data"))
    r.add_argument("--fresh", action="store_true", help="ignore any checkpoint")
    r.add_argument("--trench-every", type=float, default=3.0, metavar="MIN",
                   help="paper-buy new, almost-migrated and migrated coins with no entry rules, at most one per stage every MIN minutes "
                        "(needs the Helius feed; 0 = off)")
    r.add_argument("--verbose", action="store_true")
    _common(r)
    r.set_defaults(fn=cmd_run)
    p = sub.add_parser("replay")
    p.add_argument("--split", default="test")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--sample", type=float, default=None)
    p.add_argument("--parity", action="store_true", help="research config that mirrors the offline simulator (never for trading)")
    p.add_argument("--frames", type=float, default=0.0, help="record a dashboard frame every N simulated seconds")
    p.add_argument("--data", default=str(ROOT / "data" / "replay"))
    p.add_argument("--result", default="", help="write the A/B summary JSON here")
    p.add_argument("--export-prior", default="", help="write S.A.G.E's learned posterior here when the replay ends")
    _common(p)
    p.set_defaults(fn=cmd_replay)
    q = sub.add_parser("pretrain")
    q.add_argument("--limit", type=int, default=0)
    q.add_argument("--sample", type=float, default=None)
    q.add_argument("--data", default="")
    q.add_argument("--result", default="")
    q.add_argument("--export-prior", default="")
    _common(q)
    q.set_defaults(fn=cmd_pretrain)
    s = sub.add_parser("status")
    s.add_argument("--data", default=str(ROOT / "data"))
    s.set_defaults(fn=cmd_status)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
