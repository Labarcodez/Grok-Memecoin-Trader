# NIGHT SNIPER // SWARM

A **paper-trading** desk for brand-new Solana memecoin launches on pump.fun, run by 15 cooperating agents (ML models, rules, and an optional LLM layer) that talk to each other over a typed message bus. The dashboard (`index.html`) shows every stage, every paper trade, and every message the agents exchange.

> **Strictly paper-only.** There is no wallet, no private key and no order endpoint anywhere in this repo, and CI scans the code for key material and transaction-signing calls. Nothing here trades real money, and that stays true until you explicitly decide otherwise.

The Grok bots (F.R.I.D.A.Y, A.P.O.L.L.O, V.E.R.O.N.I.C.A, M.E.R.C.U.R.Y, H.O.M.E.R, J.A.R.V.I.S, K.A.R.E.N) are **retired**. The agents that carry those names now are new code in `swarm/`.

---

## What the evidence says (read this first)

| Question | Answer | Where it comes from |
|---|---|---|
| Can the models rank launches by who will graduate? | **Yes.** Test AUC 0.90 (2 min after launch) and 0.96 (5 min); the top 1% of scores graduates 12× to 24× more often than average. | `ml/reports/EVALUATION.md` |
| Does trading that ranking make money after costs? | **No edge found.** No selection has a positive mean net return, and none has a confidence interval above zero. | same report, offline simulation |
| What happened when the full swarm traded the held-out block with the production gate (policy v0.5.0, with halts)? | **76 paper trades, mean −13.5% per trade (95% CI −22.4% to −3.9%), $200 → $138.57**, then the drawdown halt stopped trading. | an earlier v0.5 replay (numbers kept here; the bundled replay now shows the v0.6 `explore` run) |
| What if the loss halts are removed and the same fixed gate keeps trading (v0.6, profile `gate`)? | **123 paper trades, mean −10.3% per trade (95% CI −17.5% to −3.2%), $200 → $103.84.** Removing the stop did not help: a strategy that loses on average loses more when allowed to continue. | `data/ab/gate_7.json` |
| What do the self-learning agents do (profiles `sage` and `explore`, 3 seeds each)? | **0 full-size entries.** 1 to 7 small exploratory probe trades per run, ending between $195 and $206. That is noise around flat, not an edge. | `data/ab/`, `scripts/ab_test.sh` |
| Did the learner find a profitable region on its own? | **No.** On validation it is well calibrated for launches it rates as losers (predicted −7% earns −7%) but over-optimistic for ones it rates as winners (153 rated positive at T=120 earned about −3%; 70 at T=300 earned about −8%): the winner's curse. It therefore refuses to enter until the realised record of similar calls beats costs, and that never happens on this data. | `data/ab/pretrain_val_walkforward.json` |
| Does the swarm do the same thing as the research code? | **Yes.** On the whole 41,042-launch test block it took the same 20,459 trades with 100% identical exit reasons. | `data/parity.json` |
| Is it ready for real money? | **No.** The edge monitor requires at least 300 closed trades with the whole 95% interval above zero. Paper fills also ignore MEV, failed transactions and queue position, all of which make real results worse. | W.A.R.D.E.N |

In short: the models are good at finding launches that migrate; the costs of buying them (125 bps fee per side, tips, price impact, a 60-second delay) are larger than what that skill earns. The desk is built to find that out honestly and to stop itself, not to hide it. If a live edge ever appears, the monitor will show it with a confidence interval, and you can decide what to do then.

Caveats on the replay: it is one 85-hour block (2026-07-11 to 2026-07-14) that includes a data outage, 76 trades is a small sample, and the SOL price is an assumed $60. The result agrees with the offline study, which is why I trust the direction but not the exact number.

---

## The trench desk: new, almost migrated and migrated coins (pump.fun, Bonk, StonkFun, Bags)

`run` also paper-trades all three stages with **no hand-written entry rules** (`swarm/trenches.py`; needs the Helius feed).

| Stage | When a coin is looked at |
|---|---|
| New pairs | 30 s and 120 s after launch, while under 60% of the curve |
| Almost migrated | when the curve reaches 60%, then 85% |
| Migrated | on arrival, then 10 and 30 minutes later |

pump.fun is streamed from the chain. **Bonk (letsbonk.fun), StonkFun and Bags** are polled from GeckoTerminal and Jupiter
(`swarm/providers/launchpads.py`, no key), so they are noticed tens of seconds late and priced a few seconds behind; they launch far
less often than pump.fun. Their paper fills assume 1% per side for launchpad and pool fees, plus the coin's own Token-2022 transfer
fee where it has one, and use half the reported liquidity for price impact.

For every such moment the desk simulates what a buy would have earned under three selling styles (scalp, swing, runner), whether or
not it bought, and trains one small model per stage and style on those results. Safety flags, copycat names and volume are inputs to
those models, not vetoes. It buys the best fifth of what it has recently seen (at most one per stage every 3 minutes,
`--trench-every MIN`, `0` = off) at the $5 minimum, and only sizes up once a model says a stage and style beats costs.

### What they learned from past coins

The desk no longer starts from nothing. `swarm/trench_models/` holds small models trained on 135,000 past pump.fun launches (July 2026,
no Mayhem coins), using the same measurements as the live desk. The live learner starts by believing them and corrects itself from
what it sees. On days held back from training, replaying the desk's own buying logic, mean simulated return per $5 buy was:

| Stage | Without history | With history | Every coin |
|---|---|---|---|
| New pairs | -10.2% | -9.9% | -11.3% |
| Almost migrated | -17.4% | -15.1% | -20.4% |
| Migrated | -14.0% | -10.5% | -10.5% |

**All still lose.** The differences between the first two columns are within the uncertainty. The ratings do separate coins (almost
migrated, best-rated fifth: -7% against -20% for all), but not by enough to cover costs. About 7 points of every $5 round trip are
the assumed fixed priority fee (0.003 SOL per side). These days have been used by earlier tests here, and past prices are one-minute
bars, so forward paper trading is the only fresh evidence.

Every candidate the running desk scores is appended to `data/trench_data.jsonl` with its eventual result. To retrain with it:

```
pip install duckdb pandas
python -m swarm.tools.train_trenches --corpus ../corpus --live data/trench_data.jsonl
```

Read this before believing a number on that panel:

* Buys are **expected to lose** on current evidence. No edge is claimed.
* Paper fills use a 5 s delay with fees and price impact. Real sniping adds failed transactions and faster bots, so live results would
  be worse.
* **Mayhem-mode coins are not scanned or traded at all**: they are dropped from the feed, at launch and at migration. (Their trades
  did not follow the curve price, up to about 45% off, so a paper fill would be made up.)
* For pump.fun, "almost migrated" and "migrated" only cover coins the desk saw launch, plus migrations announced while it runs.
* Trench trades use the same paper balance but are kept out of the model strategy's edge monitor.

## The AI reviewer (optional)

One model call can review each buy with what the agents found. On the model strategy it may only shrink or veto. On trench buys it
runs in the background, its verdict is only recorded and scored against the outcome, and every 20 closed trades it rewrites a short
playbook it reads next time. For Claude: `pip install anthropic`, then put `SWARM_LLM_MODEL=claude-opus-5-6` and
`ANTHROPIC_API_KEY=...` in a local `llm.env` (git-ignored) in the folder the desk runs from. It is billed by Anthropic per call.

## Shadow paper test: the 1-minute quick sell

A second search (23 Dec 2026) tried 12,600 selling rules, retrained profit models with the other agents' signals (copycats, crowding, tape anomaly, creator history, recent graduation rate) and looked at trading after graduation. Almost everything still lost after costs:

| What was tried | Result |
|---|---|
| 12,600 exit rules x 21 buy filters at 2 and 5 minutes | no dependable profit; the few positive combinations were small samples with intervals far below zero |
| Profit models fed the other agents' signals | ranking improves very slightly; the top picks still lose |
| Trading after graduation | pools are often drained to a few dollars; on pools with at least $5,000 the two candidates lost 4% and 11% on test days |
| Decide at 1 minute, sell quickly | **positive on test days**, see below |

The survivor decides 60 s after launch, fills a minute later and sells at +10%, -10%, a 15% pullback, 80% curve or after 10 minutes.

| Test days (2026-07-11 onward) | picks | mean net | 95% interval | without the best 3 |
|---|---|---|---|---|
| research bars | 86 | +6.4% | -1.7% to +14.5% | +2.9% |
| the live code path | 92 | +4.4% | -2.9% to +11.9% | +1.6% |
| buying every eligible launch | 9,251 | about -8% | | |

**This is not a proven edge.** It was the best of hundreds of setups, its interval includes zero, it lost 11% per trade on one training day when trained on less data, and it disappears if fills are 2 minutes late or each side is 3% worse. MEV and competition from other bots are not modelled. So the desk does not trade it. With the Helius feed, `swarm/shadow.py` records what it would have done to `data/shadow_scalp.jsonl`, apart from the $200 balance; the Evidence tab and `python -m swarm.cli status` show the running result. It needs 300 closed paper trades before it means anything. Retrain with `python ml/scripts/train_scalp.py` (needs the corpus).

## Two live-feed fixes (23 Dec 2026)

Comparing what the models saw live with what they were trained on showed two mismatches in the Helius feed:

- **Mayhem launches were not being blocked.** The desk has a hard veto for them (their curve does not follow the standard pricing, and no return statistic covers them), but the live feed never set the flag, so the veto never fired and the learner trained on them. In samples they were 70-80% of launches. The flag is now read from the launch event (it matched the on-chain account on 77 of 77 launches).
- **The first bar counted the launch-second buys.** The training bars start at the first trade after launch; the live bar started at the untouched launch price and counted the creator's own buy as volume, which inflated first-minute returns, price range and volume. Bar 0 now skips the launch second.

Labels the learner collected before these fixes include Mayhem launches.

## Run it

```bash
pip install -r requirements.txt
python -m swarm.cli doctor                   # checks models, data and the live APIs
scripts/run_local.sh                         # paper loop + dashboard at http://127.0.0.1:8000/index.html
scripts\windows_start.bat                  # Windows: double-click; clones, installs, runs the paper loop and opens the dashboard (ran on one Windows laptop; not tested on a clean machine)
python -m swarm.cli replay --split test --frames 3600 --data data/replay   # rebuild the demo (needs the training corpus, not in this repo)
python -m pytest tests -q                    # 55 desk tests (plus 43 in ml/tests)
```

The dashboard is static, so any static host works (GitHub Pages, or `python -m http.server`). It shows live data when it can find a `state.json` that a run has written, and otherwise the bundled historical replay, clearly labelled **REPLAY**. Add `?src=replay` to force the replay.

**Live prices (your own machine only):** during a run on the Helius feed the desk also rewrites `data/prices.json` every second, and the Desk tab shows every watched coin's price, market cap and one-minute change, with your profit or loss on what you hold. pump.fun curve prices are streamed; Bonk, StonkFun, Bags and migrated coins are polled every few seconds. Profit is marked before the selling fee.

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

Risk policy (v0.6.0, default profile `explore`): at most 8 open positions, one per creator, three per category; about 8% of equity per trade at most (mood and the learner can only make it smaller); **no daily-loss or drawdown halt** (they are paper-only limits and remain available as `--profile guarded`, which is v0.5 exactly); exits at 90% curve, 15% trailing pullback, 30% hard stop, 30-minute time stop, 4-minute dead tape. The fixed p_grad entry gate (top 3% of validation scores) is replaced by S.A.G.E's decision in `explore` and `sage`, and kept in `gate` and `guarded`.

## The self-learning layer (v0.6)

You asked for agents that learn on their own, with rewards, punishments and emotions. Here is what that is in this code, and what it is not.

- **S.A.G.E (`swarm/agents/sage.py`)** is an online Bayesian model of the net return of every candidate. It learns from the counterfactual outcome of *every* scored launch, traded or not, so it never needs to lose money to learn. It decides **enter**, **probe** (a small exploratory buy of a top-decile candidate, with a 1% to 5% chance, so it can keep testing its own beliefs) or **skip**. It only enters when (a) its own estimate beats costs with a margin and (b) the realised record of its past predictions at least that optimistic, with at least 100 samples, is itself above zero by two standard errors. Rule (b) exists because rule (a) alone failed: see the evidence table.
- **D.A.R.W.I.N (`swarm/agents/darwin.py`)** keeps the reward ledger, the desk's mood, and the lives. **Rewards and punishments:** every agent's call is scored against what *not trading* would have earned (blocking a loser pays, letting one through costs). Advisors (S.A.G.E, S.E.N.T.I.N.E.L, S.P.E.C.T.E.R, K.A.R.E.N) whose average reward stays below -0.20 over 80 calls are **benched**: their binding veto is suspended and they must earn a positive average over 120 probation calls to return. **Being turned off:** when the paper bankroll can no longer fund a minimum position the desk **dies**; the next life starts with a fresh $200 paper sleeve and keeps everything that was learned. Lifetime PnL counts every refill.
- **Mood (`swarm/affect.py`)** is five numbers computed from outcomes: valence, confidence, fear (distance below a slowly decaying equity peak and the losing streak), frustration (consecutive losses, triggering a 20-minute cooling-off after 5) and curiosity (how uncertain S.A.G.E still is). They shrink the position size, raise the entry bar and change how often it probes. They can only make the desk **smaller or more selective, never bigger** than the policy caps (unit-tested over a 2,000-step random sequence of wins, losses and equity moves).

**What this is not.** These are control signals, not feelings; nothing in the code experiences anything, and I will not claim otherwise. I deliberately did **not** put shutdown threats into the language-model prompts: a deterministic model cannot care, and pressure framing tends to make language models erratic or risk-seeking. "Being turned off" is a selection rule on the paper desk, which is the only form in which it can change behaviour.

**What the test shows.** The mood, ledger and lives layer was barely exercised on the real data, because the learner almost never trades (so there are no losing streaks for fear to react to), and the A/B cannot say whether mood helps. Its mechanics are covered by `tests/test_learning_layer.py` (including a falling-market scenario where frustration reaches its maximum, the size multiplier drops to about ×0.4 and candidates are declined during the cooling-off, and a bankroll collapse that starts a second life). The honest summary: the learner's best move on this data is to mostly watch, and a layer that makes it trade more would just lose money, as the `gate` row shows.

```bash
python -m swarm.cli pretrain                         # warm S.A.G.E up on the validation block -> ml/models/sage_prior.json
python -m swarm.cli replay --profile explore --seed 7  # explore | sage | gate | guarded
bash scripts/ab_test.sh                              # the held-out A/B above (~5 min)
```

## Faster data: the optional Helius on-chain feed

With a free [Helius](https://www.helius.dev) key the desk stops polling GeckoTerminal for market data and reads pump.fun straight from the chain
(`swarm/providers/helius.py`): launches arrive about a second after they are confirmed, each token's price comes from its bonding curve, and candles are
cut on the exact launch second like the training bars. In a 7-minute live check it saw ~0.5 launches/s and missed no decision windows (the polled feed
missed about 30%). Put the key in a local, git-ignored file; it is never committed, printed or written to `state.json`:

```
echo HELIUS_API_KEY=your-key> helius.env        # in the project folder (Windows launcher: next to the .bat file)
python -m swarm.cli run --feed auto             # auto = Helius when a key is found, else GeckoTerminal; --feed gecko / helius to force
```

- **Cost.** Helius meters websocket data (2 credits per 0.1 MB; Free = 1,000,000 credits a month). Streaming every trade would burn that in a day and a half, so
  the feed subscribes only to creation events (~400 credits/h) and to each token's curve account (~600/h): about 1,000 credits an hour, ~24,000 a day. A hard daily
  budget (`HELIUS_DAILY_CREDITS`, default 30,000, kept across restarts) switches the desk back to GeckoTerminal when it is spent. Raise it only if your plan is larger.
- **What it measures.** Price is exact. Volume and trade counts are lower bounds (an RPC node emits one account update per slot, so trades in the same ~0.4 s slot net out):
  within ~6% of GeckoTerminal for ordinary tokens, up to ~2x low for the hottest. Models trained on gross volume therefore see slightly lower volume on hot tokens; the
  scores in a live check ran a little lower than on the polled feed. This improves coverage and timing. It does not create an edge: the A/B found none.
- **Only standard curves** (30 SOL / 1.073B tokens) are tracked; others are counted as `nonstandard_curve` (1 to 9% of launches in the checks I ran).
- The GitHub Actions workflow stays on the keyless feed (`--feed gecko`); no key is stored on GitHub.

## What was and was not tested

- **Tested:** 55 desk tests and 43 research-code tests (including the Helius feed on synthetic websocket messages and a full desk decision on chain bars); a held-out A/B of four policy profiles on the 41,042-launch test block; a full-corpus parity replay against the research simulator; a full gated replay of the held-out block; the live loop against the real GeckoTerminal, DexScreener and RugCheck APIs (minutes at a time), including a checkpoint save and resume; the Helius feed live for 7 minutes (0 missed windows, ~950 credits/hour, key absent from every file written); the dashboard in headless Chrome on desktop and phone widths.
- **Not tested:** a multi-hour live run (and so the learner's behaviour on live data, where creator and holder features are missing); the 75-minute outcome labelling on live data (only with a shortened setting); the GitHub Actions workflow on GitHub; the Helius feed on Windows or for more than minutes at a time.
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
data/ab/                   held-out A/B results (profiles gate / sage / explore) and the validation walk-forward
tests/                     pytest suite
scripts/                   run_local.sh, windows_start.bat, publish_state.sh
swarm/providers/           live.py (GeckoTerminal, DexScreener, RugCheck), helius.py (on-chain feed), corpus.py (replay)
.github/workflows/         ci.yml (tests, secret scan), swarm-live.yml (paper loop)
legacy/index_v1.html       the old dashboard, kept for reference
docs/                      architecture, agent reference, runbook
```
