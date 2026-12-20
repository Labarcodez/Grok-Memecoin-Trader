# GROK MEME BOTS — Night Sniper Terminal

**Paper-trading multi-bot memecoin desk** focused exclusively on Solana launchpads (pump.fun, Raydium, PumpSwap, Meteora, LaunchLab, etc.).

**Repository:** https://github.com/Labarcodez/Grok-Memecoin-Trader

**Status:** Strictly paper-only. No live orders or real funds are used. Starting paper balance: **$200**.

---

## 1. Project Overview & Purpose

This is a standalone memecoin paper-trading system designed for fast-moving Solana launchpad tokens. It is intentionally separated from any broader "Universal Agent Trader" equity/crypto desk.

Goals:
- Continuously scan new and graduating Solana memecoins across major launchpads
- Score candidates with multi-factor checks (momentum, liquidity, volume, rug flags, curve progress)
- Execute paper trades only under strict risk rules
- Track full P&L (realized + unrealized) for the dedicated `SOL_MEME_PAPER` sleeve
- Provide a visual dashboard and centralized reporting

All activity is paper-only and remains so until explicitly approved otherwise.

---

## 2. Dashboard (`index.html`)

The main visual interface is a single-file HTML dashboard called the **Night Sniper Terminal**.

Key features:
- Starts with $200 paper balance
- Multi-platform filters: PUMP / BONK / RAY / ALL / ALMOST (near-migrated)
- Simulated live "Just Created" pair stream + attempts to pull real DexScreener data
- Full P&L displays in header, position panels, fills, and ledger
- Modern glassmorphism UI, mobile-friendly
- Paper ledger persists in browser localStorage
- Pipeline-style stages inspired by original night-sniper concept (NEW → CONTRACT → HOLDERS → DEV/LP → BUY/SELL)

**To run with live data:**
```bash
python -m http.server 8000
# Then open http://localhost:8000/index.html
```
Serving locally avoids CORS issues with DexScreener API calls. When run as a local file, it falls back to hardcoded + simulated streams.

---

## 3. Bots & Roles (Memecoin Sleeve Only)

All bots below have been instructed to report **only** on the `SOL_MEME_PAPER` sleeve. Non-memecoin trades are excluded.

| Bot | Role | Routine / Cadence |
|-----|------|-------------------|
| **F.R.I.D.A.Y** | Market Scanner | Every 5 minutes. Widened scan covering ~1,000 unique pairs per cycle across Solana (pump.fun, PumpSwap, Raydium, Meteora, LaunchLab, etc.), plus ETH/Base. Scores candidates ≥75 with no hard rug flags and queues watch items. |
| **A.P.O.L.L.O** | Paper Trader / Evaluator | Every 10 minutes. Evaluates F.R.I.D.A.Y candidates, opens/closes paper positions under current risk rules, manages time-stops and exits. |
| **V.E.R.O.N.I.C.A** | Risk Manager | Owns and enforces the `SOL_MEME_PAPER` risk policy (currently v0.4.5). Has veto power. |
| **M.E.R.C.U.R.Y** | Exit Monitor | Watches open positions for time-stops, dead-tape, pullbacks, and exit triggers. |
| **H.O.M.E.R** | X / Social Monitor | ~30-minute digests of memecoin trends and mentions on X. |
| **J.A.R.V.I.S** | Central Reporting Hub | Collects updates from the above bots and posts consolidated memecoin-only summaries every 15–30 minutes (or on material changes). |

**Reporting flow:**
Specialist bots → J.A.R.V.I.S → consolidated updates to user.

---

## 4. Risk Policy — `SOL_MEME_PAPER` Sleeve (v0.4.5)

Paper-only rules currently in force:

- **Starting sleeve balance:** $200
- **Entry requirements:** Score ≥ 75, no hard rug flags
- **Position limits:** Maximum **8 concurrent positions**. Per-trade size scales down proportionally when holding 7–8 positions.
- **Per-trade caps:**
  - Risk: ≤ 2% of sleeve (~$4)
  - Notional: ≤ 8% of sleeve (~$16)
- **Combined exposure caps:**
  - Open risk: ~12% of sleeve (~$24)
  - Open notional: ~50% of sleeve (~$100)
- **Exit rules:**
  - 4-hour time-stop (exit if < +0.5R)
  - 45-minute dead-tape exit
  - Prefer exits near 90–95% pump.fun curve progress or on ~15% pullbacks
  - Fresh momentum required for new entries
- **Relaxed early-name gates:** Age exceptions, unlocked LP allowed on very young pools, softened copycat penalties, momentum reclaim, high-relative-volume fast-track, H.O.M.E.R X soft boost.

Hard vetoes (rugged, freeze authority, extreme holder concentration, honeypot, etc.) remain absolute.

---

## 5. Current Paper Results (as of ~1:15 PM CT, 20 Dec 2026)

**Sleeve equity:** ~**$210.03** (from $200 start)

**P&L:**
- Realized: **+$8.24** (2 wins, 1 loss)
- Unrealized: ~**+$1.79**
- Total: **+$10.03** (+5.0%)

**Closed trades:**
- TIGRE-SOL (AP-003) — TP1, **+$7.33**
- CLARUS-SOL (AP-004) — Stop, **-$3.57**
- NEURA-SOL (AP-006) — TP1, **+$4.48**

**Open positions (4 of 8):**
- SANTAMOUSE-SOL (AP-002) — in profit
- ELSE-SOL (AP-005) — in profit
- DREAM-SOL (AP-007) — recently opened
- INSTAR-SOL (AP-008) — recently opened (high-volume fast-track)

All figures are paper-only and exclude any non-memecoin activity.

---

## 6. Data Sources & Scanning

- Primary: DexScreener (Solana pairs)
- Launchpads: pump.fun, PumpSwap, Raydium, Meteora, LaunchLab, and others
- Secondary: GeckoTerminal, RugCheck / GoPlus for safety flags
- Social: X (via H.O.M.E.R)

F.R.I.D.A.Y currently scans ~1,000 unique pairs per 5-minute cycle with loosened early filters while retaining hard rug disqualifiers.

---

## 7. Architecture Notes

- **Paper ledger:** Tracked by A.P.O.L.L.O and reported via J.A.R.V.I.S. Dashboard uses localStorage for browser-side persistence.
- **Separation:** This memecoin sleeve is isolated from any broader equity or non-memecoin crypto trading.
- **Reporting:** J.A.R.V.I.S is the single source of consolidated updates for the user.
- **Versioning:** Risk policy is versioned (currently v0.4.5). Scanner and evaluation routines are updated via bot automations.

---

## 8. How Another Agent Should Use This Repo

1. Read this README for full context.
2. Check `index.html` for the visual dashboard implementation.
3. Query the live bots (especially J.A.R.V.I.S, A.P.O.L.L.O, F.R.I.D.A.Y) for the absolute latest open positions and P&L.
4. Never assume live trading is active — everything is paper-only unless explicitly changed.
5. Respect the current risk policy (v0.4.5) and the 8-position cap with proportional sizing.

---

**Last updated:** 20 December 2026 (post 1:15 PM CT cycle)

Everything remains strictly paper-only.
