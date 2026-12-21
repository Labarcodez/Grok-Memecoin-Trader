#!/usr/bin/env bash
# Reproduces the held-out A/B (docs: README "The self-learning layer"). ~5 minutes on 2 cores. Paper only.
#   gate     v0.5 fixed model gate, loss halts removed, no learner
#   sage     S.A.G.E learner only (3 seeds)
#   explore  S.A.G.E + mood + reward ledger + lives (3 seeds)
# The S.A.G.E prior comes from the validation block (`python -m swarm.cli pretrain`), never from the test block.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="${1:-data/ab}"; mkdir -p "$OUT"
PRIOR="${SWARM_SAGE_PRIOR:-ml/models/sage_prior.json}"
run_one() { p=$1; s=$2
  python3 -m swarm.cli replay --split test --profile "$p" --seed "$s" --sage-prior "$PRIOR" \
    --data "/tmp/swarm_ab/${p}_$s" --result "$OUT/${p}_$s.json" > "/tmp/swarm_ab_${p}_$s.log" 2>&1 && echo "done $p $s"; }
export -f run_one; export OUT PRIOR
mkdir -p /tmp/swarm_ab
printf '%s\n' "gate 7" "sage 7" "sage 8" "sage 9" "explore 7" "explore 8" "explore 9" | xargs -P 2 -L 1 bash -c 'run_one $0 $1'
python3 - "$OUT" <<'PY'
import json, glob, sys
for f in sorted(glob.glob(sys.argv[1] + "/*_[0-9].json")):
    r = json.load(open(f)); m = r["mean_net"]
    print(f"{f.split('/')[-1][:-5]:10s} trades={r['trades']:4d} mean_net={'n/a' if m is None else format(m, '+.3f')} equity=${r['equity_usd']:.2f} lives={r.get('n_lives')}")
PY
