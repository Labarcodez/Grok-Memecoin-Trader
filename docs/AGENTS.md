# The 13 agents

Kinds: **rules** = deterministic code, **ml** = trained or fitted models, **hybrid** = rules plus an optional LLM annotation that is only ever data, never an order.
Topics and message kinds below are the real ones on the bus (`swarm/bus.py`, `swarm/schemas.py`). The dashboard's **Agents** tab shows the same table with live counts.

| Agent | Kind | Job | Listens to | Says |
|---|---|---|---|---|
| F.R.I.D.A.Y | rules | Scans every new pair and wakes the desk at each model decision age (120 s and 300 s after launch). Drops pairs that are inactive or already graduated. | market feed (no bus topics) | `candidate` |
| H.O.M.E.R | hybrid | Narrative desk: theme, how crowded it is, how close the name is to a recent launch (copycat score). | `scan.candidate` | `narrative` |
| O.R.A.C.L.E | ml | Runs the tabular model ensemble: graduation probability, expected net return, reliability interval, out-of-distribution check. | `scan.candidate` | `scores` |
| S.E.N.T.I.N.E.L | rules | Hard vetoes and soft flags from launch-time facts and the RugCheck report (e.g. Mayhem-mode curves are excluded because their pricing cannot be verified). | `scan.candidate` | `safety` |
| S.P.E.C.T.E.R | ml | Flags a candle history that looks unlike anything in the training window. | `scan.candidate` | `anomaly` |
| V.E.R.O.N.I.C.A | rules | Collects every opinion on a candidate, applies the written policy and limits, sizes the position (counting orders still in flight), and is the only agent that can change policy. | `model.scores`, `safety.report`, `micro.anomaly`, `narrative.report`, `redteam.challenge`, `atlas.validation`, `warden.edge`, `learn.proposal` | `proposal`, `decision` |
| K.A.R.E.N | hybrid | Red team: argues against every proposed entry. It can shrink or veto a position and can never enlarge one. | `risk.proposal` | `challenge` |
| A.P.O.L.L.O | rules | Paper executor: turns approved decisions and exit signals into simulated fills after the modelled delay. Holds no keys and signs nothing. | `risk.decision`, `exit.signal` | `order`, `fill`, `note` |
| M.E.R.C.U.R.Y | rules | Watches each open position bar by bar with the same exit rules the validator replays: curve exit, trailing stop, hard stop, time stop, dead tape. | `exec.fill` | `exit_signal` |
| W.A.R.D.E.N | rules | Edge monitor: mean net return per trade with a cluster-bootstrap 95% interval, a shadow baseline of untraded candidates, and the live-readiness check. Benches the desk when the edge is proven negative. | `exec.fill`, `learn.outcome` | `edge` |
| E.V.O.L.V.E | ml | Labels each candidate 75 minutes after the decision, tracks drift (PSI), fits Platt recalibrations and exit-rule alternatives, and proposes changes. | `scan.candidate`, `model.scores` | `outcome`, `param_proposal` |
| A.T.L.A.S | rules | Validates every proposal out of sample, on candidates the proposer did not fit, with a multiple-testing penalty. Rejects when the interval includes zero or the sample is too small. | `learn.proposal` | `validation` |
| J.A.R.V.I.S | hybrid | Coordinator: sees every message, keeps the shared picture, writes `state.json`, the per-trade conversation log and the hourly digest. | everything | `digest` |

## Who can do what

- **Place or size an order:** only V.E.R.O.N.I.C.A approves (after K.A.R.E.N), only A.P.O.L.L.O fills, and A.P.O.L.L.O's fills are simulated.
- **Enlarge a position:** nobody. K.A.R.E.N can only shrink or veto.
- **Change policy:** only V.E.R.O.N.I.C.A, on an A.T.L.A.S `validation` with `accept`. Every change is appended to `policy_history.jsonl`.
- **Stop trading:** V.E.R.O.N.I.C.A (daily-loss and drawdown halts), and W.A.R.D.E.N through V.E.R.O.N.I.C.A when the edge is proven negative.
- **The LLM:** optional; it fills structured, clamped fields for H.O.M.E.R, K.A.R.E.N and J.A.R.V.I.S. A malformed or missing reply is ignored. It has a call budget per hour and a circuit breaker.
