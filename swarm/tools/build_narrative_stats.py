"""Category base rates (graduation rate and mean simulated trade return) from the TRAIN block only -> ml/models/narrative_stats.json."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb
import pandas as pd

import swarm
from swarm.narrative import categorize


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/home/claude/data/work")
    ap.add_argument("--out", default=str(swarm.ML / "models" / "narrative_stats.json"))
    a = ap.parse_args()
    con = duckdb.connect(f"{a.work}/work.duckdb", read_only=True)
    tok = con.execute("SELECT mint, name, symbol, grad FROM tok WHERE split = 'train'").fetchdf()
    tok["cat"] = [categorize(n, s) for n, s in zip(tok.name, tok.symbol)]
    ret = pd.read_parquet(f"{a.work}/launch_T120.parquet", columns=["mint", "split", "std_curve", "ret_net"])
    ret = ret[(ret.split == "train") & ret.std_curve]
    tok = tok.merge(ret[["mint", "ret_net"]], on="mint", how="left")
    out = {}
    for c, g in tok.groupby("cat"):
        r = g.ret_net.dropna()
        out[c] = {"n": int(len(g)), "grad_rate": float(g.grad.fillna(False).astype(bool).mean()),
                  "n_traded": int(len(r)), "mean_ret_net_T120": float(r.mean()) if len(r) else None}
    base = float(tok.grad.fillna(False).astype(bool).mean())
    Path(a.out).write_text(json.dumps({"base_grad_rate": base, "categories": out, "source": "train block only"}, indent=1))
    print(json.dumps({"base": base, **{k: (v["n"], round(v["grad_rate"], 4)) for k, v in out.items()}}, indent=0))


if __name__ == "__main__":
    main()
