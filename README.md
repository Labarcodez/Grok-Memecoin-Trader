# GROK MEME BOTS — Night Sniper Terminal

Paper-trading multi-bot memecoin desk focused on Solana launchpads (pump.fun, Raydium, PumpSwap, Meteora, and more).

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
- **F.R.I.D.A.Y** — 5-minute widened DexScreener + pump.fun scanner (~1,000 unique pairs per cycle across Solana, ETH, Base)
- **A.P.O.L.L.O** — 10-minute memecoin paper evaluation cycle (entries/exits under current risk rules)
- **V.E.R.O.N.I.C.A** — Risk manager with paper-only Solana memecoin sleeve (v0.4.5)
- **M.E.R.C.U.R.Y** — Exit monitoring (time-stops, dead-tape, pullbacks)
- **H.O.M.E.R** — 30-minute X (Twitter) memecoin trend digests

All activity is **strictly paper-only**. No live orders or real funds.

## Risk Policy (SOL_MEME_PAPER sleeve)
Current version: **v0.4.5** (paper-only)

Key rules:
- Starting sleeve: $200
- Score ≥75 required, hard rug flags blocked
- Max **8 concurrent positions** (per-trade size scales down at 7–8 opens)
- Per-trade: ≤2% risk (~$4) / ≤8% notional (~$16)
- Combined exposure capped at ~12% risk / 50% notional
- Fast-trade focus:
  - 4-hour time-stop (exit if < +0.5R)
  - 45-minute dead-tape exit
  - Fresh momentum required for entries
  - Prefer exits near 90–95% pump.fun progress or 15% pullbacks
- Relaxed gates for early names (age exceptions, unlocked LP on young pools, softened copycats, momentum reclaim, high-relative-volume fast-track, H.O.M.E.R X soft boost)

## Current Paper Results (memecoin sleeve only — as of 11:55 AM MST)
- Realized P&L: **+$3.76** (TIGRE +$7.33, CLARUS -$3.57)
- Open positions (3 of 8):
  - SANTAMOUSE (AP-002) — underwater ~-$2.38
  - ELSE-SOL (AP-005) — new long via high-volume fast-track
  - NEURA-SOL (AP-006) — new pump.fun launch
- Total sleeve P&L (including unrealized): **+$1.38**
- Sleeve equity: **~$201.38**

Non-memecoin trades are tracked separately and excluded from this sleeve.

## Project Status
Dashboard, risk rules (v0.4.5), widened scanner (~1,000 pairs/cycle), and paper PNL tracking are active.  
Everything remains paper-only while the desk continues scanning and refining.
