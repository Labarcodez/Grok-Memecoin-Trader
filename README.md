# GROK MEME BOTS — Night Sniper Terminal

Paper-trading multi-bot memecoin desk focused on Solana launchpads (pump.fun, Raydium, PumpSwap, Meteora).

## Dashboard
- `index.html` — Live multi-launchpad night sniper terminal
- Starts at $200 paper balance
- Multi-platform filters (PUMP / BONK / RAY / ALL / ALMOST)
- Simulated live new-pair stream + DexScreener attempts
- Full PNL displays (header, position, fills, ledger)
- Modern glass UI, mobile-friendly
- Paper ledger persists in localStorage

**To run live data:**  
Serve locally (`python -m http.server 8000`) so DexScreener calls succeed past CORS.

## Bots & Routines
- **F.R.I.D.A.Y** — Continuous DexScreener + pump.fun scanning and scoring
- **A.P.O.L.L.O** — 10-minute memecoin paper evaluation cycle (entries/exits)
- **V.E.R.O.N.I.C.A** — Risk manager with paper-only Solana memecoin sleeve
- **M.E.R.C.U.R.Y** — Exit monitoring (time-stops, dead-tape, pullbacks)
- **H.O.M.E.R** — 30-minute X (Twitter) memecoin trend digests

All activity is **strictly paper-only**. No live orders or real funds.

## Risk Policy (SOL_MEME_PAPER sleeve)
Current version: **v0.4.4** (paper-only)

Key rules:
- Starting sleeve: $200
- Score ≥75 required, hard rug flags blocked
- Small sizing (max ~2% risk / 8% notional per trade, max 3 positions)
- Fast-trade focus:
  - 4-hour time-stop (exit if < +0.5R)
  - 45-minute dead-tape exit
  - Fresh momentum required for entries
  - Prefer exits near 90–95% pump.fun progress or 15% pullbacks
- Relaxed gates for early names (age, unlocked LP on young pools, softened copycats, momentum reclaim, high-relative-volume fast-track, H.O.M.E.R X soft boost)

## Current Paper Results (memecoin sleeve only)
- Realized P&L: **+$3.76** (TIGRE +$7.33, CLARUS -$3.57)
- Open: SANTAMOUSE (AP-002)
- Sleeve equity: ~$202.93

Non-memecoin trades are tracked separately and excluded from this sleeve.

## Project Status
Dashboard, risk rules, bot routines, and PNL tracking are active and documented.  
Everything remains paper-only while the desk continues scanning and refining.
