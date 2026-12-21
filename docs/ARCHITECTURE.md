# Architecture

## Principle

**The LLM proposes, the ML scores, the risk agent disposes.** Language models can describe and argue; they cannot move money. Numbers come from fitted models and from rules written down in advance. The risk agent has the last word, and a separate monitor measures whether the whole thing actually makes money.

## Message bus (`swarm/bus.py`)

- In-process and typed: `Msg{id, ts, topic, sender, kind, payload, to, reply_to, corr}`. `corr` is the case id (`<mint>:<decision age>`), so one deliberation can be read as one conversation.
- Agents subscribe to topics. They never call each other.
- Delivery is synchronous and ordered (`drain()`); a sender never receives its own message.
- Every message is validated against its schema. A malformed one is rejected and counted in `bus.dropped` (tests run the bus in strict mode, where it raises instead). J.A.R.V.I.S subscribes to everything and keeps the most recent messages with their payloads, plus every message of each trade-relevant conversation, for the dashboard. Whole-run totals per sender, kind and edge are counted on the bus.

## One decision

1. F.R.I.D.A.Y emits `candidate` for a launch at age 120 s or 300 s.
2. H.O.M.E.R, O.R.A.C.L.E, S.E.N.T.I.N.E.L and S.P.E.C.T.E.R each answer with `narrative`, `scores`, `safety`, `anomaly`; S.A.G.E answers O.R.A.C.L.E's `scores` with a `valuation` (enter / probe / skip, with its expected net return and uncertainty).
3. V.E.R.O.N.I.C.A waits for all five, then publishes a `proposal` (approve and size, or reject with the first failing gate). Gates in order: safety, model, tape, risk limits.
4. K.A.R.E.N publishes a `challenge` on approved proposals (accept, shrink, or veto).
5. V.E.R.O.N.I.C.A publishes the `decision` (`enter` or `skip`). A.P.O.L.L.O publishes an `order`, then a `fill` after the modelled delay.
6. M.E.R.C.U.R.Y watches the position and publishes `exit_signal`; A.P.O.L.L.O sells.
7. 75 minutes after the decision E.V.O.L.V.E publishes the `outcome` (did it graduate, what would a buyer have made), which feeds W.A.R.D.E.N, the recalibration fits and the shadow baseline.

## Paper broker (`swarm/broker.py`) and costs

125 bps fee per side, 0.003 SOL tip per transaction, price impact from the bonding-curve reserves (about position size / virtual SOL reserve), and a 60-second delay between signal and fill. Returns are net of all of it. The research cost model assumes a 0.25 SOL position; the swarm sizes each paper trade from the policy (about 6.7% of equity, roughly $13 on $200, from the 2% per-trade risk limit at the 30% hard stop). The same cost model and exit rules are used by the research simulator, and `data/parity.json` shows the swarm reproducing it trade for trade.

## Learning loop

E.V.O.L.V.E → `param_proposal` → A.T.L.A.S `validation` → V.E.R.O.N.I.C.A applies via the policy store → `policy_history.jsonl`. A proposal is accepted only if its out-of-sample gain has a 95% interval above zero on enough untouched candidates. In the full replay every proposal was rejected, correctly: the intervals included zero.

What adapts: score calibration (Platt scaling), exit parameters, and the drift flags. What does not: the tree models themselves (the training corpus is not in this repo), and the entry gate threshold, which is fixed on validation data and pre-registered in the policy.

## Self-learning layer (v0.6)

- **Counterfactual labels.** E.V.O.L.V.E simulates the default exit for *every* scored candidate (not just traded ones) and publishes the result in `outcome.shadow_ret`. S.A.G.E and D.A.R.W.I.N both learn from that, so learning does not depend on risking money.
- **S.A.G.E** (`swarm/agents/sage.py`, `swarm/learn/bayes.py`): Bayesian ridge regression per decision age on 20 features, with exponential forgetting (effective window about 3,000 labels) and a target winsorised at +200%. A prior can be pre-trained on the validation block (`swarm.cli pretrain`) and exported as `ml/models/sage_prior.json`; a live run starts from it and a checkpoint resumes from its own posterior. Probe draws use a seeded generator, so a replay is deterministic.
- **D.A.R.W.I.N** (`swarm/agents/darwin.py`, with the mood and ledger classes in `swarm/affect.py`): see the README. Everything it does is a control signal on the paper desk. Mood is applied inside V.E.R.O.N.I.C.A (size multiplier, cooling-off) and S.A.G.E (entry strictness, probe rate) and can only tighten.
- **Profiles** (`swarm/policy.py` `PROFILES`): `explore` (default: learner + mood + ledger + lives), `sage` (learner only), `gate` (v0.5 fixed gate, no halts), `guarded` (v0.5 exactly). The profile is part of the policy and is shown on the dashboard.
- **Why the entry guard is what it is.** The first version entered whenever S.A.G.E's own lower bound was above zero; on the validation block those calls were systematically over-optimistic (171 entries, 14 trades, mean -2.8% with a 95% interval of -33% to +26%). Entry now also requires the realised record of past predictions at least that optimistic to be above zero by two standard errors (minimum 100 samples). The cost: a real edge confined to a rare tail needs thousands of labels before it is believed.

## State and persistence

- J.A.R.V.I.S writes `state.json` (the dashboard's only input), appends every closed trade with its whole conversation to `trade_log.jsonl`, and, when enabled, a filtered bus log in `bus.jsonl` (not published; large).
- `swarm/checkpoint.py` pickles the broker, market memory, labelling queues and agent state atomically, so a restart resumes where it stopped.
- Live: `swarm/live.py` + `swarm/providers/live.py` poll GeckoTerminal for new pump.fun pools and candles, DexScreener for graduation status, and RugCheck for token reports, inside a request budget.
- Live, on-chain (optional): `swarm/providers/helius.py` replaces the GeckoTerminal part with a Helius websocket (creation events + one account subscription per token). `FallbackFeed` routes to it while it is healthy and to GeckoTerminal when it is down or out of its daily credit budget; both use the same pool ids (a pump.fun pool is its bonding-curve address). Its candles are cut on the exact launch second (`candles_to_bars(..., anchor=)`), and `LiveEngine.anchored` remembers which tokens were registered that way. `swarm/secrets.py` loads keys from local files only and scrubs them from errors and from `state.json`.
- Replay: `swarm/engine.py` + `swarm/providers/corpus.py` feed recorded launches through the same agents in simulated time.

## Dashboard data flow

`state.json` (full snapshot) → browser. In replay mode `frames.json` holds hourly snapshots the Desk tab scrubs through. No numbers are computed server-side for display only; the page derives nothing it cannot see in the snapshot except layout (e.g. summing exit reasons from the trade list).


## Future live boundary

The current package remains paper-only. Any future live adapter must be isolated from research agents and LLMs, receive only bounded intents approved by deterministic risk controls, and use an external signer boundary. See [LIVE_READINESS.md](LIVE_READINESS.md) for evidence, security, execution and promotion gates.
