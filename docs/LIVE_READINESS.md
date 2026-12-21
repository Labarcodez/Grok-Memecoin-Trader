# Future live-trading readiness

## Current state

This repository remains paper-only. It has no wallet signer, transaction submission path, live order endpoint, or permission to move funds. Current held-out evidence reports negative mean net returns after modelled costs. A strong graduation classifier is not proof of a profitable entry/exit strategy.

The intended destination is a live-capable system only after a separately reviewed promotion process. This document defines that process; it does not enable it.

## Non-negotiable architecture boundaries

1. Research plane: ingestion, features, models, LLM notes, agent debate, strategy search, replay and paper execution. It has no signing capability.
2. Risk plane: deterministic policy evaluation, account/exposure limits, stale-data checks, kill switches and promotion checks. It is independent of agent rewards, mood, LLM output and model confidence.
3. Execution plane (future, disabled): isolated transaction builder/simulator/submitter. It receives a fully validated, bounded intent; it does not accept arbitrary agent-generated transactions.
4. Signer boundary (future, external): private keys never enter the research process, LLM prompts, dashboard, CI, logs, checkpoints or ordinary environment dumps. Prefer a dedicated signer or hardware-backed custody with a separate process identity.

No model, LLM, agent ledger, policy learner or dashboard action may enable live execution. Enabling it requires a separate, deliberate operator-controlled deployment change and a fresh risk review.

## Promotion gates

All gates must pass; no weighted average can compensate for a failed gate.

- Evidence: at least 300 independently closed paper trades across multiple market regimes and a pre-registered evaluation protocol. The 95% confidence interval for net return after all measured costs must have a lower bound above zero. Report expectancy, median, tail loss, profit factor, drawdown, turnover, exposure, win/loss distribution and calibration. Use block/bootstrap intervals where trades overlap or cluster by launch, creator or regime.
- Out-of-sample integrity: walk-forward evaluation with chronological splits, purging/embargo for overlapping labels, creator/wallet grouping where appropriate, and a final untouched holdout. Record every strategy/parameter trial to measure selection bias. Do not repeatedly tune against the final holdout.
- Execution realism: paper simulator includes observed priority fees, confirmation latency, stale blockhash expiry, transaction failures, slippage, pool depth, partial/failed exits, migration and venue changes, adverse selection and periods where liquidity disappears. Compare quotes with actual public chain outcomes before any funded pilot.
- Operational reliability: no unresolved critical test failures; deterministic replay; restart/recovery tests; provider gap detection and reconciliation; clock and data freshness checks; alerting; immutable audit records; documented rollback.
- Risk controls: hard maximum notional, per-token and correlated exposure, creator/wallet concentration, daily loss and peak drawdown stops, max fee/tip, max slippage, max pending transactions, maximum open positions and a global kill switch. Limits must be enforced outside the agents.
- Security: threat model, dependency audit, secret scan, signer isolation, transaction program allowlist, address validation, simulation before submit, idempotency, replay protection, and no private-key material in GitHub or logs.

## Staged rollout

1. Historical replay and walk-forward research.
2. Continuous paper operation with complete decision/fill logs.
3. Shadow execution: build and simulate transactions but never sign or submit; compare predicted and observed execution.
4. Explicitly authorized canary with a separately funded, tightly capped wallet, manual monitoring and immediate kill switch.
5. Scale only after the canary independently meets the same net-edge and reliability criteria.

A failed gate returns the system to paper mode. A profitable paper result does not automatically authorize a live deployment.

## Solana execution requirements for a future adapter

- Simulate every transaction against a recent state before submission and reject simulation errors.
- Bound compute-unit limit, priority fee, slippage and total lamports at the risk service; do not let the strategy choose unbounded values.
- Track signature status through confirmation/finality, handle blockhash expiry, and reconcile account/transaction state after disconnects.
- Treat RPC WebSocket notifications as an event feed, not a complete ledger: reconnect, backfill missing slots/signatures and reconcile against HTTP RPC/account state.
- Measure end-to-end latency and actual fees. Never infer a fill solely from a submitted transaction or an optimistic quote.
- Support venue-specific program allowlists and token/pool identity checks. Reject unknown programs and unexpected account metas.

Official references: [Solana RPC overview](https://solana.com/docs/rpc), [WebSocket RPC methods](https://solana.com/docs/rpc/websocket), and [priority fees](https://solana.com/developers/cookbook/transactions/add-priority-fees).

## Research priorities

1. Reconcile live feature availability with training features and record missingness by source/time.
2. Keep unbiased research sampling separate from prioritized candidate discovery.
3. Separate graduation, net-return, rug, liquidity-survival and execution-quality targets.
4. Keep counterfactual simulator labels distinct from observed execution outcomes.
5. Add wallet/creator graph features only with timestamp-correct, provenance-tracked data.
6. Add venue adapters behind a normalized event/token interface only when each provider has a tested source and explicit data-quality contract.
7. Promote new agents only when ablation tests show incremental out-of-sample value; do not add agents for naming or complexity alone.

## Immediate engineering checklist

- [x] Hard safety flags fail closed and cannot be overridden by advisor benching.
- [x] CI runs both tests/ and ml/tests/.
- [ ] Add integration tests for all decision gates and agent-failure paths.
- [ ] Add explicit data-feed freshness and gap/reconciliation metrics.
- [ ] Expand simulator with empirical failed-transaction and execution-delay distributions.
- [ ] Add experiment registry and untouched-holdout governance.
- [ ] Add normalized venue adapter contracts and contract tests.
- [ ] Add a signed, operator-controlled live-mode release process only after all gates pass.
