# Runbook

Everything is paper. If you ever see a request for a wallet key, an RPC signer or an exchange API secret in this project, stop: that is not part of the design.

## Run on your own machine (best for gap-free running)

```bash
pip install -r requirements.txt
python -m swarm.cli doctor
scripts/run_local.sh        # loop + dashboard on http://127.0.0.1:8000/index.html, restarts itself, resumes from data/checkpoint.pkl
python -m swarm.cli status  # one-screen summary of data/state.json
```

Your laptop has to stay awake and online. Stop with Ctrl-C; the checkpoint is saved on exit and every two minutes.

## Run on GitHub Actions

`.github/workflows/swarm-live.yml` runs every 6 hours (and on demand from the Actions tab), for up to ~5.7 hours per run. Each run restores `checkpoint.pkl` and the policy files from the `data` branch, runs the loop, and every minute force-pushes `state.json`, `trade_log.jsonl`, the policy files and the checkpoint to the `data` branch as a single rewritten commit (`scripts/publish_state.sh`). The dashboard reads `state.json` from `raw.githubusercontent.com`, which can lag a few minutes because of GitHub's cache.

Things to know:

- **Gaps.** A hosted job is capped at 6 hours and scheduled runs can start late, so launches in the gap are missed and the "STALE" chip appears on the dashboard. Use the local runner for a continuous record.
- **Unproven.** The steps were exercised against a local git remote and the loop itself was run against the real APIs for minutes, but the workflow has not run on GitHub yet. Check the first run's log (the `run-log` artifact) before relying on it.
- **Pages.** To host the dashboard, enable GitHub Pages for the `main` branch (root). It is a static site.
- **Start over.** Run the workflow manually with `fresh = true` to reset to $200 and ignore the checkpoint.
- **Cost.** Public repositories get free Actions minutes; private ones are metered.

- **Pickle safety.** `checkpoint.pkl` is a Python pickle. Only resume from checkpoints this project wrote; never load one from somewhere you do not control.

## Optional LLM layer

Set `SWARM_LLM_MODEL` (required to enable) and `SWARM_LLM_API_KEY` or `XAI_API_KEY`, and optionally `SWARM_LLM_BASE_URL` (default `https://api.x.ai/v1`) and `SWARM_LLM_MAX_CALLS_PER_HOUR` (default 120). On GitHub, put the key in **Settings → Secrets → Actions** as `SWARM_LLM_API_KEY` and the model name in a repository variable `SWARM_LLM_MODEL`. The key is only sent in the request's Authorization header and is never written to state or logs.

## Reading the dashboard

- **LIVE vs REPLAY** is shown in the header. Replay is historical data and says so on the scrubber.
- **STALE** means the last update is older than 30 minutes.
- **HALTED** only appears in profile `guarded` (v0.5): V.E.R.O.N.I.C.A stopped new entries. A daily-loss halt (day down 10% or more) clears at the next UTC day. A drawdown halt (equity 30% or more below its peak) does **not** clear by itself; review the evidence, then start over with `--fresh` (or the `fresh` workflow input) if you want to continue.
- **BENCHED** (header) means W.A.R.D.E.N proved a negative edge and the profile stops trading on it (`guarded` only). In the **Minds** tab, a benched *advisor* loses advisory influence until it earns its way back. Deterministic hard safety flags and an issued red-team veto are never overridden by advisor benching.
- **Minds tab:** mood, trust and reward per agent, lives, and S.A.G.E's calibration. A flat mood means the desk is mostly watching, which is expected.
- **Profiles:** `python -m swarm.cli run --profile explore|sage|gate|guarded` (default `explore`). To reproduce the held-out comparison: `bash scripts/ab_test.sh`. To refresh S.A.G.E's prior: `python -m swarm.cli pretrain` (validation block only).
- "missed window" and "api budget deferred" count launches the free API budget could not fetch in time. They are expected and large on the GeckoTerminal feed and should be near zero on the Helius feed.
- **Helius feed:** `meta.feed` in `state.json` (and the header label) shows whether the on-chain feed is live (`credits_today`, `daily_budget`, tracked tokens, reconnects). `python -m swarm.cli doctor` checks the key and decodes a live launch without printing the key. If the label says "GeckoTerminal (Helius down)", the stream is disconnected or the day's credit budget is spent (see `last_error`); it recovers by itself. To rotate a key, edit `helius.env` and restart.

## Known data quirks

- Some replay trades enter tokens whose bars show a curve above 100% with no graduation event recorded, and then see a roughly 90% price discontinuity (for example the ANSEMINU trade on 2026-07-14). The research simulator treats these identically, so they are kept rather than removed; the parity check would otherwise not match.
- The test block contains a data outage (2026-07-11 20:04 to 2026-07-13 10:00 UTC), which is why the replay equity curve is flat in the middle.
- SOL/USD is fixed at an assumed $60 in replay; live uses the price the feed reports.

## Rebuilding the replay demo

Needs the research corpus (`work.duckdb`, `launch_T*.parquet`), which is not in this repo:

```bash
python -m swarm.cli replay --split test --frames 3600 --data data/replay
rm data/replay/bus.jsonl     # 22 MB, not needed by the dashboard
```


## Future live deployment

There is no live wallet or transaction submission path. Do not add a private key to this project or its GitHub secrets. A future live adapter requires the full promotion and security review in [LIVE_READINESS.md](LIVE_READINESS.md); positive paper results alone do not enable it.
