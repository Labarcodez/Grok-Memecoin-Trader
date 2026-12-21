"""Message kinds, their required payload fields, and one-line human renderings for the dashboard chatter feed."""
from __future__ import annotations

from typing import Any

NUM = (int, float)


class SchemaError(ValueError):
    pass


# kind -> {required field: type or tuple of types}
KINDS: dict[str, dict[str, Any]] = {
    "candidate": {"case": str, "mint": str, "symbol": str, "phase": str, "age_s": NUM, "features": dict, "snapshot": dict, "meta": dict},
    "scores": {"case": str, "mint": str, "degraded": bool, "model_versions": dict},
    "safety": {"case": str, "mint": str, "hard_flags": list, "soft_flags": list, "score": NUM},
    "anomaly": {"case": str, "mint": str, "score": NUM, "flags": list},
    "narrative": {"case": str, "mint": str, "category": str, "copycat_sim": NUM, "heat": NUM},
    "valuation": {"case": str, "mint": str, "action": str, "mu": NUM, "sigma": NUM, "lcb": NUM, "size_mult": NUM, "reasons": list},
    "mood": {"mood": dict, "trigger": str},
    "reward": {"event": str, "rewards": dict},
    "life": {"event": str, "life": int},
    "proposal": {"case": str, "mint": str, "approve": bool, "size_usd": NUM, "stop_pct": NUM, "reasons": list},
    "challenge": {"case": str, "mint": str, "stance": str, "size_mult": NUM, "reasons": list, "source": str},
    "decision": {"case": str, "mint": str, "action": str, "size_usd": NUM, "stop_pct": NUM, "reasons": list},
    "order": {"order_id": str, "case": str, "mint": str, "side": str, "reason": str},
    "fill": {"order_id": str, "case": str, "mint": str, "side": str, "price": NUM, "qty": NUM, "usd": NUM, "t": NUM},
    "exit_signal": {"case": str, "mint": str, "reason": str, "fraction": NUM},
    "outcome": {"case": str, "mint": str, "traded": bool},
    "edge": {"status": str, "n_trades": int, "trading_enabled": bool, "reasons": list},
    "param_proposal": {"pid": str, "path": str, "old": object, "new": object, "rationale": str},
    "validation": {"pid": str, "accept": bool, "n": int, "reasons": list},
    "policy_update": {"version": str, "changes": list},
    "digest": {"text": str, "stats": dict},
    "heartbeat": {"agent": str, "status": str},
    "note": {"text": str},
}

TOPICS = {  # kind -> topic (routing key); subscriptions match on topic
    "candidate": "scan.candidate", "scores": "model.scores", "safety": "safety.report", "anomaly": "micro.anomaly",
    "narrative": "narrative.report", "valuation": "model.value", "mood": "affect.mood", "reward": "ledger.reward", "life": "ledger.life", "proposal": "risk.proposal", "challenge": "redteam.challenge", "decision": "risk.decision",
    "order": "exec.order", "fill": "exec.fill", "exit_signal": "exit.signal", "outcome": "learn.outcome", "edge": "warden.edge",
    "param_proposal": "learn.proposal", "validation": "atlas.validation", "policy_update": "risk.policy", "digest": "jarvis.digest",
    "heartbeat": "sys.heartbeat", "note": "sys.note",
}


def validate(kind: str, payload: dict) -> None:
    spec = KINDS.get(kind)
    if spec is None:
        raise SchemaError(f"unknown message kind '{kind}'")
    for k, t in spec.items():
        if k not in payload:
            raise SchemaError(f"{kind}: missing field '{k}'")
        v = payload[k]
        if t is object:
            continue
        if isinstance(v, bool) and t is not bool and bool not in (t if isinstance(t, tuple) else (t,)):
            raise SchemaError(f"{kind}.{k}: bool where {t} expected")
        if not isinstance(v, t):
            raise SchemaError(f"{kind}.{k}: expected {t}, got {type(v).__name__}")


def _f(x, nd=2):
    try:
        return f"{float(x):.{nd}f}"
    except (TypeError, ValueError):
        return "?"


def describe(kind: str, p: dict) -> str:
    """One plain-English line per message, used by the dashboard's agent-chatter feed."""
    sym = p.get("symbol") or (p.get("mint", "")[:6])
    if kind == "candidate":
        return f"{sym} entered the {p['phase']} pipeline at age {_f(p['age_s'], 0)}s"
    if kind == "scores":
        bits = [f"{k}={_f(p[k], 3)}" for k in ("p_grad", "p_fail", "p_rug", "p_dump60", "ev_pred") if p.get(k) is not None]
        return f"{sym}: " + " ".join(bits) + (" (degraded inputs)" if p.get("degraded") else "")
    if kind == "safety":
        return f"{sym}: {len(p['hard_flags'])} hard / {len(p['soft_flags'])} soft safety flags" + (f" - {p['hard_flags'][0]}" if p["hard_flags"] else "")
    if kind == "anomaly":
        return f"{sym}: tape anomaly {_f(p['score'])}" + (f" ({', '.join(p['flags'][:2])})" if p["flags"] else "")
    if kind == "valuation":
        return (f"{sym}: S.A.G.E expects {p['mu']:+.1%} net (lower bound {p['lcb']:+.1%}) -> {p['action'].upper()}"
                + (f" at x{p['size_mult']:.2f}" if p["action"] in ("probe", "enter") else ""))
    if kind == "mood":
        m = p["mood"]
        return (f"desk mood ({p['trigger']}): valence {m['valence']:+.2f}, confidence {m['confidence']:.2f}, fear {m['fear']:.2f}, "
                f"frustration {m['frustration']:.2f}, curiosity {m['curiosity']:.2f} -> size x{m['size_mult']:.2f}")
    if kind == "reward":
        r = p["rewards"]
        top = sorted(r.items(), key=lambda kv: kv[1])
        return f"{p['event']}: " + ", ".join(f"{a} {v:+.2f}" for a, v in (top[:2] + top[-2:] if len(top) > 4 else top))
    if kind == "life":
        return p.get("text") or f"life {p['life']}: {p['event']}"
    if kind == "narrative":
        return f"{sym}: narrative '{p['category']}', copycat similarity {_f(p['copycat_sim'])}"
    if kind == "proposal":
        return f"{sym}: {'APPROVE' if p['approve'] else 'REJECT'} ${_f(p['size_usd'])} - {'; '.join(p['reasons'][:2])}"
    if kind == "challenge":
        return f"{sym}: red team {p['stance'].upper()} x{_f(p['size_mult'])} - {'; '.join(p['reasons'][:2]) or 'no objection'}"
    if kind == "decision":
        return f"{sym}: {p['action'].upper()} ${_f(p['size_usd'])} - {'; '.join(p['reasons'][:2])}"
    if kind == "order":
        return f"{sym}: {p['side'].upper()} order ({p['reason']})"
    if kind == "fill":
        return f"{sym}: {p['side'].upper()} filled ${_f(p['usd'])} @ {p['price']:.3e}"
    if kind == "exit_signal":
        return f"{sym}: exit {_f(p['fraction'] * 100, 0)}% - {p['reason']}"
    if kind == "outcome":
        return f"{sym}: outcome logged ({'traded' if p['traded'] else 'shadow'})"
    if kind == "edge":
        return f"edge monitor: {p['status']} (n={p['n_trades']}, trading {'ON' if p['trading_enabled'] else 'OFF'})"
    if kind == "param_proposal":
        return f"proposal {p['pid']}: {p['path']} {p['old']} -> {p['new']}"
    if kind == "validation":
        return f"proposal {p['pid']}: {'ACCEPTED' if p['accept'] else 'rejected'} ({'; '.join(p['reasons'][:1])})"
    if kind == "policy_update":
        return f"policy now {p['version']}"
    if kind == "digest":
        return p["text"][:140]
    if kind == "heartbeat":
        return f"{p['agent']} {p['status']}"
    return p.get("text", kind)[:140]
