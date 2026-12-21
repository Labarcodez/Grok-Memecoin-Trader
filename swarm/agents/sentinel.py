from __future__ import annotations

from swarm.agents.base import Agent


# RugCheck marks "Single holder ownership" as danger on almost every fresh pump.fun token, because the bonding-curve account itself
# holds most of the supply. Treating every "danger" as a veto would block the whole market, so only risks about powers that let the
# creator take money out are hard vetoes; the rest are soft flags that K.A.R.E.N weighs. (Checked on live payloads, Dec 2026.)
HARD_RISK_PATTERNS = ("freeze authority", "mint authority", "honeypot", "rugged", "transfer fee", "can be minted", "blacklist")


def parse_rugcheck(rep: dict | None) -> tuple[list[str], list[str]]:
    """Map a RugCheck summary (risks[] with a level) to (hard, soft) flags. Unknown shapes yield no flags."""
    if not rep:
        return [], []
    hard, soft = [], []
    for r in rep.get("risks") or []:
        name = str(r.get("name", "risk"))
        lvl = str(r.get("level", "")).lower()
        if lvl == "danger" and any(k in name.lower() for k in HARD_RISK_PATTERNS):
            hard.append(f"rugcheck: {name}")
        elif lvl in ("danger", "warn"):
            soft.append(f"rugcheck: {name}")
    return hard, soft


class Sentinel(Agent):
    name = "S.E.N.T.I.N.E.L"
    role = "Contract and creator safety: hard vetoes and soft flags from launch-time facts and the RugCheck report"
    kind = "rules"
    subscribes = ("scan.candidate",)

    def handle(self, m) -> None:
        p = m.payload
        meta = p["meta"]
        hard, soft = [], []
        pol = self.ctx.policy.get("entry.launch")
        if meta.get("is_mayhem") in (1, True) and pol.get("block_mayhem", True):
            hard.append("Mayhem-mode curve: pricing/reserves unverified (excluded from all return statistics)")
        h2, s2 = parse_rugcheck(meta.get("rugcheck"))
        hard += h2
        soft += s2
        rugs = meta.get("creator_past_rugs")
        if rugs is not None and rugs == rugs and rugs >= 100:
            soft.append(f"serial launcher: {int(rugs)} past rugs")
        if meta.get("creator_past_tokens") is not None and meta["creator_past_tokens"] == meta["creator_past_tokens"] \
                and meta["creator_past_tokens"] >= 500:
            soft.append(f"{int(meta['creator_past_tokens'])} tokens launched by this creator")
        score = max(0.0, 1.0 - 0.6 * min(len(hard), 1) - 0.1 * len(soft))
        self.say("safety", {"case": p["case"], "mint": p["mint"], "hard_flags": hard, "soft_flags": soft, "score": score},
                 corr=p["case"], reply_to=m.id)
