# Research and engineering roadmap

This roadmap prioritizes measurable improvements to the current system. It deliberately avoids expanding the agent roster until the data and evaluation foundations can prove that a new component improves net outcomes.

## Phase 1 — safety and reproducibility

- Make deterministic hard safety independent of agent reputation, learned mood, LLMs and reward ledgers.
- Fail closed when safety reports, required model outputs or critical feed state are missing.
- Run the complete test suite, including vendored ML research tests, in CI.
- Add tests for stale feeds, missing messages, agent exceptions, checkpoint compatibility and replay determinism.
- Keep generated runtime state and private data out of public Git history; publish only sanitized, intentionally public artifacts.

## Phase 2 — data and market coverage

- Define canonical token, creator, pool, venue, swap, liquidity and market-event schemas with source timestamps, observed-at timestamps, slot/signature and provenance.
- Maintain separate ingestion lanes for unbiased research sampling and priority live surveillance.
- Detect websocket gaps, stale pools, duplicate events, clock skew and provider disagreement; backfill and reconcile before labelling.
- Model token identity across launchpad-to-DEX migration. Add pump.fun, Bonk and DEX venue adapters only after source contracts and test fixtures exist.
- Persist raw append-only events separately from normalized derived tables; use Parquet/DuckDB for research and SQLite for compact operational/agent memory.

## Phase 3 — targets and execution economics

- Keep graduation probability as one target, not the trading objective.
- Predict net returns at multiple horizons, catastrophic-loss/rug risk, liquidity survival, wallet/creator risk, momentum persistence and execution quality.
- Maintain three distinct labels: market counterfactual, executable quote/fill outcome, and realized paper/real execution outcome.
- Calibrate costs by venue, liquidity, size, time and congestion. Include failure probability, delay, priority-fee competition, slippage, adverse selection and exit liquidity.
- Report expected value after fees and uncertainty, not only rank/AUC or graduation lift.

## Phase 4 — evaluation and strategy lab

- Use chronological walk-forward folds, purging/embargo for overlapping outcome windows and creator/wallet grouping to reduce leakage.
- Keep a final holdout untouched until a strategy version is frozen. Record all experiments and rejected variants to quantify multiple-testing/selection bias.
- Compare against no-trade, simple threshold, random eligible sampling and fixed baseline strategies.
- Evaluate net expectancy, confidence intervals, calibration, tail loss, maximum drawdown, turnover, capacity, fill rate and sensitivity to cost assumptions.
- Run candidate strategies in parallel paper sleeves; promote only with a pre-registered rule and reproducible artifact.

## Phase 5 — shared intelligence and agent governance

- Build an evidence store of token outcomes, creator/wallet history, market regimes, feature snapshots, agent claims, decisions and realized outcomes.
- Retrieve similar historical launches with time-correct features and show similarity evidence rather than only a confidence score.
- Score agents by incremental value in ablations and conditional accuracy by regime; account for correlated evidence and duplicated sources.
- Add proposed specialist agents only when a concrete data source, output contract, evaluation and owner exist. Potential roles include wallet coordination, liquidity/bonding-curve dynamics, narrative velocity, early momentum and strategy discovery.
- A disagreement resolver should aggregate evidence quality, independence and conditional performance, never use majority vote alone.

## Phase 6 — future live readiness

Follow LIVE_READINESS.md. Keep the research plane unable to sign or submit transactions. Build a shadow transaction path before a separately authorized canary. No self-promotion to live mode.

## Dashboard direction

Add panels for source health/gaps, candidate provenance, wallet/creator graph evidence, execution-cost estimates versus outcomes, experiment registry, strategy leaderboard, agent ablations and promotion-gate status. Preserve full decision reconstruction for every traded and rejected candidate.
