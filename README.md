# NIGHT SNIPER // SWARM

A **paper-trading** desk for brand-new Solana memecoin launches on pump.fun, run by 13 cooperating agents (ML models, rules, and an optional LLM layer) that talk to each other over a typed message bus. The dashboard (`index.html`) shows every stage, every paper trade, and every message the agents exchange.

> **Strictly paper-only.** There is no wallet, no private key and no order endpoint anywhere in this repo, and CI scans the code for key material and transaction-signing calls. Nothing here trades real money, and that stays true until you explicitly decide otherwise.

The Grok bots (F.R.I.D.A.Y, A.P.O.L.L.O, V.E.R.O.N.I.C.A, M.E.R.C.U.R.Y, H.O.M.E.R, J.A.R.V.I.S, K.A.R.E.N) are **retired**. The agents that carry those names now are new code in `swarm/`.

---

## What the evidence says (read this first)

| Question | Answer | Where it comes from |
|---|---|---|
| Can the models rank launches by who will graduate? | **Yes.** Test AUC 0.90 (2 min after launch) and 0.96 (5 min); the top 1% of scores graduates 12× to 24× more often than average. | `ml/reports/EVALUATION.md` |
| Does trading that ranking make money after costs? | **No edge found.** No selection has a positive mean net return, and none has a confidence interval above zero. | same report, offline simulation |
| What happened when the full swarm traded the held-out block with the production gate (policy v0.5.0)? | **76 paper trades, mean −13.5% per trade (95% CI −22.4% to −3.9%), $200 → $138.57**, then the drawdown halt stopped trading. | replay in `data/replay/`, visible on the dashboard |
| Does the swarm do the same thing as the research code? | **Yes.** On the whole 41,042-launch test block it took the same 20,459 trades with 100% identical exit reasons. | `data/parity.json` |
| Is it ready for real money? | **No.** The edge monitor requires at least 300 closed trades with the whole 95% interval above zero. Paper fills also ignore MEV, failed transactions and queue position, all of which make real results worse. | W.A.R.D.E.N |

In short: the models are good at finding launches that migrate; the costs of buying them (125 bps fee per side, tips, price impact, a 60-second delay) are larger than what that skill earns. The desk is built to find that out honestly and to stop itself, not to hide it. If a live edge ever appears, the monitor will show it with a confidence interval, and you can decide what to do then.

Caveats on the replay: it is one 85-hour block (2026-07-11 to 2026-07-14) that includes a data outage, 76 trades is a small sample, and the SOL price is an assumed $60. The result agrees with the offline study, which is why I trust the direction but not the exact number.

---

## Run it

```bash
pip install -r requirements.txt
python -m swarm.cli doctor                   # checks models, data and the live APIs
scripts/run_local.sh                         # paper loop + dashboard at http://127.0.0.1:8000/index.html
python -m swarm.cli replay --split test --frames 3600 --data data/replay   # rebuild the demo (needs the training corpus, not in this repo)
python -m pytest tests -q                    # 18 tests
```

The dashboard is static, so any static host works (GitHub Pages, or `python -m http.server`). It shows live data when it can find a `state.json` that a run has written, and otherwise the bundled historical replay, clearly labelled **REPLAY**. Add `?src=replay` to force the replay.

**Keep it running from GitHub:** `.github/workflows/swarm-live.yml` runs the loop for ~6 hours at a time and publishes `state.json` to an orphan `data` branch that the dashboard reads. Details and limits are in `docs/RUNBOOK.md`. I could not run that workflow from where I built this, so treat it as unproven until its first run succeeds.

**Optional LLM layer:** set `SWARM_LLM_MODEL` and `SWARM_LLM_API_KEY` (or `XAI_API_KEY`) as environment variables or GitHub secrets. The language model only writes notes and structured opinions; it cannot place or size an order. Without it the swarm runs rules-only and the ML models still score everything.

## Dashboard

| Tab | What you see |
|---|---|
| **Desk** | Pipeline counts per stage, new deploys / close to migration / latest decisions, candle chart with the paper entry and exit, order ticket, results, trending, transactions. In replay it has a time scrubber. |
| **Agent bus** | Who talks to whom, a searchable feed of every message with its raw payload, and the full conversation behind any trade, open position or near miss. |
| **Trades** | Every paper trade, exit-reason breakdown, equity curve, mean return with its confidence interval. Click a trade for its chart and what the agents said. |
| **Agents** | All 13: role, kind (rules / ML / hybrid), what each listens to and says, message counts, errors. |
| **Evidence** | The edge verdict, the offline evaluation, the parity check, model calibration, drift, and what a paper test does not model. |
| **Learning** | Every parameter proposal, the out-of-sample validation verdict, policy history and the current limits. |
| **Grok archive** | The retired Grok-era results, labelled unverified. |

Everything on the page comes from `state.json`; the browser invents nothing. Token names are untrusted text from the chain and are always inserted as plain text.

## How the swarm works

```
 new pump.fun launch
        │  F.R.I.D.A.Y wakes the desk at 2 min and 5 min after launch
        ▼
 H.O.M.E.R narrative   O.R.A.C.L.E models   S.E.N.T.I.N.E.L safety   S.P.E.C.T.E.R tape
        └───────────────┬───────────────┬───────────────┘
                        ▼
              V.E.R.O.N.I.C.A  (policy, sizing, limits)  ──►  K.A.R.E.N red team (can only shrink or veto)
                        ▼
              A.P.O.L.L.O  paper fill after a 60 s modelled delay  ──►  M.E.R.C.U.R.Y exit rules
                        ▼
   W.A.R.D.E.N edge monitor ◄─ outcomes ─ E.V.O.L.V.E learner ─ proposals ─► A.T.L.A.S validator ─► V.E.R.O.N.I.C.A applies
                        ▼
              J.A.R.V.I.S  writes state.json for the dashboard
```

The rule of the house is **"the LLM proposes, the ML scores, the risk agent disposes."** Agents never call each other: they publish typed messages and the bus delivers them in order. Only V.E.R.O.N.I.C.A can change policy, and only after A.T.L.A.S confirms the change on data the proposer did not fit. W.A.R.D.E.N benches the desk if the edge is proven negative. See `docs/ARCHITECTURE.md` and `docs/AGENTS.md`.

Risk policy (v0.5.0): entry gate set at the top 3% of validation scores; at most 8 open positions, one per creator, three per category; about 8% of equity per trade; daily-loss halt at 10% and drawdown halt at 30%; exits at 90% curve, 15% trailing pullback, 30% hard stop, 30-minute time stop, 4-minute dead tape.

## What was and was not tested

- **Tested:** 18 unit and integration tests; a full-corpus parity replay against the research simulator; a full gated replay of the held-out block; the live loop against the real GeckoTerminal, DexScreener and RugCheck APIs (minutes at a time), including a checkpoint save and resume; the dashboard in headless Chrome on desktop and phone widths.
- **Not tested:** a multi-hour live run; the 75-minute outcome labelling on live data (only with a shortened setting); the GitHub Actions workflow on GitHub.
- **Live data is thinner than the training data.** The free APIs give no creator history, dev buy, Mayhem flag or holder data, and the API budget limits coverage to a random sample of launches (shown as "missed window" and "api budget deferred" counts). The models were evaluated with features that exist live, but the research numbers used every launch.
- The learner recalibrates scores and tunes exit parameters. It does **not** retrain the tree models: the training corpus is not in this repo.

## Grok-era results (archived, unverified)

The previous README reported equity of about $210 (+$10.03, 2 wins and 1 loss closed) as of 1:15 PM CT on 20 Dec 2026. Those figures were reported by the Grok bots themselves; there was no fill log or price record to check them against, and three closed trades say nothing about skill. The old dashboard (`legacy/index_v1.html`) also generated its balance, positions, candles and "SOLD +$X" banners with `Math.random()`, and it never actually called DexScreener despite what the old README said. Archived in `data/archive_grok.json`, shown in the **Grok archive** tab, and not used anywhere else.

## Layout

```
index.html, assets/        dashboard (vanilla JS, no dependencies)
swarm/                     the agents, bus, paper broker, risk rules, live and replay engines, CLI
ml/                        models and research code vendored from Labarcodez/Memecoin-ML-LLMs (see ml/VENDORED_FROM.txt)
data/replay/               historical replay shown by default; data/parity.json; data/archive_grok.json
tests/                     pytest suite
scripts/                   run_local.sh, publish_state.sh
.github/workflows/         ci.yml (tests, secret scan), swarm-live.yml (paper loop)
legacy/index_v1.html       the old dashboard, kept for reference
docs/                      architecture, agent reference, runbook
```
