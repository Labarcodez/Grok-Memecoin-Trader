from __future__ import annotations

import json
import math
from pathlib import Path

import swarm
from swarm.agents.base import Agent
from swarm.narrative import CopycatIndex, categorize


class Homer(Agent):
    name = "H.O.M.E.R"
    role = "Narrative and copycat desk: theme, how crowded it is, and how close the name is to a recent launch"
    kind = "hybrid"
    subscribes = ("scan.candidate",)

    def __init__(self, ctx, models_dir: Path | None = None):
        super().__init__(ctx)
        d = Path(models_dir) if models_dir else swarm.ML / "models"
        f = d / "narrative_stats.json"
        self.nstats = json.loads(f.read_text()) if f.exists() else {"base_grad_rate": 0.02, "categories": {}}
        self.index = CopycatIndex()

    def on_new_token(self, tok) -> None:
        """Index every launch as it appears (not only candidates) so copycat checks see the whole recent market."""
        sim, shared, who = self.index.query(tok.mint, tok.name, tok.symbol, self.ctx.now())
        tok.meta["_narr"] = {"sim": sim, "shared": shared, "who": who}
        self.index.add(tok.mint, tok.name, tok.symbol, self.ctx.now())

    def handle(self, m) -> None:
        p = m.payload
        tok = self.ctx.market.get(p["mint"])
        nar = (tok.meta.get("_narr") if tok else None) or {"sim": 0.0, "shared": 0, "who": None}
        cat = categorize(p["name"], p["symbol"])
        cs = self.nstats["categories"].get(cat, {})
        base = self.nstats.get("base_grad_rate", 0.02)
        rate = cs.get("grad_rate", base)
        out = {"case": p["case"], "mint": p["mint"], "category": cat, "copycat_sim": float(nar["sim"]),
               "copycat_of": nar["who"], "heat": float(math.log1p(nar["shared"])), "category_grad_rate": rate,
               "category_vs_base": rate / base if base else 1.0, "category_n": cs.get("n", 0)}
        llm = getattr(self.ctx, "llm", None)
        if llm is not None and getattr(llm, "enabled", False):
            r = self.guard(llm.narrative_read, p["name"], p["symbol"], cat)
            if r:
                out["llm"] = r
        self.say("narrative", out, corr=p["case"], reply_to=m.id)
