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
- **F.R.I.D.A.Y** — 5-minute widened DexScreener + pump.fun scanner (~1,000 unique pairs per cycle)
- **A.P.O.L.L.O** — 10-minute memecoin paper evaluation cycle
- **V.E.R.O.N.I.C.A** — Risk manager (v0.4.5 paper sleeve)
- **M.E.R.C.U.R.Y** — Exit monitoring
- **H.O.M.E.R** — 30-minute X trend digests
- **J.A.R.V.I.S** — Central reporting hub (consolidated memecoin-only updates)

All activity is **strictly paper-only**. No live orders or real funds.

## Risk Policy (SOL_MEME_PAPER sleeve)
Current version: **v0.4.5** (paper-only)

Key rules:
- Starting sleeve: $200
- Score ≥75 required, hard rug flags blocked
- Max **8 concurrent positions** (size scales at higher counts)
- Per-trade: ≤2% risk / ≤8% notional
- Combined exposure capped at ~12% risk / 50% notional
- Fast-trade focus: 4h time-stop, 45m dead-tape exit, fresh momentum required, prefer exits near 90–95% curve or 15% pullbacks
- Relaxed early-name gates + high-relative-volume fast-track + H.O.M.E.R X soft boost

## Current Paper Results (memecoin sleeve only — as of 1:15 PM CT)
- **Realized P&L:** **+$8.24** (TIGRE +$7.33, CLARUS -$3.57, NEURA +$4.48)
- **Unrealized:** ~+$1.79
- **Total sleeve P&L:** **+$10.03** (+5.0%)
- **Sleeve equity:** **~$210.03**
- **Open positions (4 of 8):**
  - SANTAMOUSE (AP-002) — in profit
  - ELSE-SOL (AP-005) — in profit
  - DREAM-SOL (AP-007) — new
  - INSTAR-SOL (AP-008) — new (high-volume fast-track)

Non-memecoin trades are excluded from this sleeve.

## Project Status
Dashboard, risk rules (v0.4.5), widened scanner, J.A.R.V.I.S reporting hub, and paper PNL tracking are active.  
Everything remains paper-only.
