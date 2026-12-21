"""The self-learning layer: posterior math, mood limits, the reward ledger, lives, halts off, and the honesty property that matters
most: on data with no edge the learner must abstain, not invent one. No network, no corpus."""
import random

import numpy as np

from swarm import risk
from swarm.affect import Affect, Ledger
from swarm.desk import BAR_ORDER, build_desk
from swarm.engine import ReplayEngine
from swarm.learn.bayes import BayesLin
from swarm.policy import DEFAULT_POLICY, PROFILES, PolicyStore, apply_profile

from test_desk_flow import SOL, FakeCT, FakeSource, make_token


# ---- the posterior -----------------------------------------------------------------------------------------
def test_bayes_recovers_a_known_relation_and_its_uncertainty_shrinks():
    rng = np.random.default_rng(1)
    m = BayesLin(3, np.zeros(3), 2.0, 0.3)
    w_true = np.array([-0.05, 0.12, 0.0])
    sd0 = m.predict(np.array([1.0, 1.0, 1.0]))[1]
    for _ in range(3000):
        x = np.array([1.0, rng.normal(), rng.normal()])
        m.update(x, float(x @ w_true + rng.normal(0, 0.3)))
    w = m.weights()
    assert np.allclose(w, w_true, atol=0.03)
    assert m.predict(np.array([1.0, 1.0, 1.0]))[1] < 0.2 * sd0


def test_bayes_roundtrip_gives_identical_predictions():
    rng = np.random.default_rng(2)
    a = BayesLin(4, np.zeros(4), 2.0, 0.4, forget=0.999)
    for _ in range(300):
        x = rng.normal(size=4)
        a.update(x, float(x[0] * 0.1 + rng.normal(0, 0.4)))
    b = BayesLin(4, np.zeros(4), 2.0, 0.4, forget=0.999)
    b.load_json(a.to_json())
    x = rng.normal(size=4)
    assert a.predict(x) == b.predict(x)


# ---- mood can only tighten --------------------------------------------------------------------------------------
def test_mood_never_raises_a_cap_whatever_happens():
    cfg = DEFAULT_POLICY["affect"] | {"enabled": True}
    rng = random.Random(3)
    aff = Affect(cfg, 200.0)
    eq, t = 200.0, 0.0
    for _ in range(2000):
        t += rng.uniform(5, 600)
        ret = rng.choice([-0.3, -0.1, 0.05, 0.4, 1.5])
        eq = max(1.0, eq * (1 + 0.08 * ret))
        aff.on_close(t, ret, rng.choice([None, -0.05, 0.2]), eq)
        aff.on_valuation(rng.uniform(0.001, 0.2))
        assert cfg["size_floor"] <= aff.size_mult() <= 1.0
        assert aff.kappa_mult() >= 1.0
        assert 0.01 <= aff.probe_eps(0.01, 0.05) <= 0.05
        assert all(0.0 <= v <= 1.0 for v in (aff.fear, aff.frustration, aff.confidence, aff.curiosity))


def test_a_losing_streak_triggers_a_cooldown_and_a_new_life_clears_fear():
    cfg = DEFAULT_POLICY["affect"] | {"enabled": True}
    aff = Affect(cfg, 200.0)
    t, eq = 1000.0, 200.0
    for _ in range(cfg["cooldown_streak"]):
        t += 60
        eq *= 0.97
        aff.on_close(t, -0.12, None, eq)
    assert aff.cooling(t + 1) and not aff.cooling(t + cfg["cooldown_s"] + 1)
    assert aff.fear > 0 and aff.size_mult() < 1.0
    aff.reset_for_new_life()
    assert aff.fear == 0 and aff.frustration == 0 and not aff.cooling(t + 1)


# ---- the ledger: reward, bench, probation ----------------------------------------------------------------------------
def _ledger():
    cfg = DEFAULT_POLICY["ledger"] | {"enabled": True}
    return Ledger(cfg, ["S.E.N.T.I.N.E.L", "V.E.R.O.N.I.C.A", "A.P.O.L.L.O"]), cfg


def test_an_advisor_that_keeps_hurting_is_benched_then_earns_its_way_back():
    led, cfg = _ledger()
    out = [led.reward("S.E.N.T.I.N.E.L", -0.8, "let a loser through", t) for t in range(cfg["bench_window"])]
    assert out[-1] == "benched" and led.is_benched("S.E.N.T.I.N.E.L")
    res = [led.reward("S.E.N.T.I.N.E.L", +0.3, "blocked a loser", t) for t in range(cfg["probation_cases"])]
    assert res[-1] == "reinstated" and not led.is_benched("S.E.N.T.I.N.E.L")


def test_probation_needs_a_positive_average_not_just_time():
    led, cfg = _ledger()
    for t in range(cfg["bench_window"]):
        led.reward("S.E.N.T.I.N.E.L", -0.8, "", t)
    res = [led.reward("S.E.N.T.I.N.E.L", -0.1, "", t) for t in range(3 * cfg["probation_cases"])]
    assert "reinstated" not in res and led.is_benched("S.E.N.T.I.N.E.L")


def test_only_benchable_advisors_can_be_benched_and_trust_stays_bounded():
    led, cfg = _ledger()
    for t in range(500):
        led.reward("V.E.R.O.N.I.C.A", -1.0, "", t)                # the risk desk owns the policy: it is never benched
        led.reward("A.P.O.L.L.O", +1.0, "", t)
    assert not led.is_benched("V.E.R.O.N.I.C.A")
    rows = {r["agent"]: r for r in led.table()}
    assert 0.0 < rows["V.E.R.O.N.I.C.A"]["trust"] < 0.2 and 0.8 < rows["A.P.O.L.L.O"]["trust"] < 1.0


# ---- profiles and halts ----------------------------------------------------------------------------------------
def test_profiles_set_what_they_say():
    base = PolicyStore().policy
    ex, sg, gt, gd = (apply_profile(base, n) for n in ("explore", "sage", "gate", "guarded"))
    for p in (ex, sg, gt):
        assert p["limits"]["daily_loss_halt_frac"] is None and p["limits"]["drawdown_halt_frac"] is None
    assert gd["limits"]["daily_loss_halt_frac"] and gd["limits"]["drawdown_halt_frac"]
    assert ex["learner"]["enabled"] and ex["affect"]["enabled"] and ex["ledger"]["enabled"] and ex["lives"]["enabled"]
    assert sg["learner"]["enabled"] and not sg["affect"]["enabled"]
    assert not gt["learner"]["enabled"] and gt["entry"]["launch"]["use_pgrad_gate"]
    assert gd["entry"]["launch"]["use_pgrad_gate"] and not gd["learner"]["enabled"]
    assert set(PROFILES) == {"explore", "sage", "gate", "guarded"}


def test_risk_check_has_no_halt_when_limits_are_none_and_keeps_the_caps():
    pol = apply_profile(PolicyStore().policy, "explore")
    why = risk.portfolio_check(pol, equity=100.0, cash=100.0, open_positions=[], size=8.0, creator=None, category="other",
                               day_start_equity=200.0, peak_equity=200.0)
    assert not any("halt" in w for w in why)                                    # down 50% on the day: still no halt
    big = risk.portfolio_check(pol, equity=100.0, cash=100.0, open_positions=[{"value_usd": 90.0, "creator": 1, "category": "dog"}],
                               size=16.0, creator=1, category="dog", day_start_equity=200.0, peak_equity=200.0)
    assert any("creator" in w for w in big)                                      # the exposure caps are still there


# ---- S.A.G.E: it must not invent an edge ---------------------------------------------------------------------------
def _sage(tmp_path, seed=7):
    ctx = build_desk(mode="replay", data_dir=tmp_path, sol_usd=SOL, log_bus=False, t0=1_800_000_000.0, seed=seed)
    sage = ctx.agents["S.A.G.E"]

    def x_of(T, feats, sc):                                                     # controlled features: one informative column
        x = np.zeros(len(sage.models[T].m0))
        x[0], x[1] = 1.0, float(feats.get("z", 0.0))
        return x
    sage._x = x_of
    return ctx, sage


def _feed(ctx, sage, rng, n, signal, start=0):
    actions = []
    for i in range(start, start + n):
        case, z = f"c{i}:120", float(rng.normal())
        ctx.records[case] = {"features": {"z": z}, "T": 120}
        sage._value({"case": case, "mint": f"m{i}", "T": 120, "p_grad": 0.05, "ev_pred": -0.07})
        actions.append(sage.cache[case]["action"])
        y = -0.07 + signal * z + float(rng.normal(0, 0.3))
        sage._learn({"case": case, "shadow_ret": y})
    return actions


def test_with_no_edge_the_learner_abstains(tmp_path):
    ctx, sage = _sage(tmp_path)
    rng = np.random.default_rng(5)
    acts = _feed(ctx, sage, rng, 4000, signal=0.0)
    assert acts[1000:].count("enter") == 0                                      # after thousands of labels it still finds nothing worth entering
    assert acts[1000:].count("skip") > 0.9 * len(acts[1000:])                   # and it mostly just watches (probes are rare by design)
    assert acts[1000:].count("probe") < 0.06 * len(acts[1000:])


def test_with_a_real_edge_it_learns_to_enter_exactly_where_it_is(tmp_path):
    ctx, sage = _sage(tmp_path)
    rng = np.random.default_rng(6)
    _feed(ctx, sage, rng, 12000, signal=0.15)                                   # +15% net per standard deviation of z, base -7%
    hi, lo = [], []
    for i in range(12000, 12400):
        for z, bucket in ((2.2, hi), (-2.0, lo)):
            case = f"d{i}{z}:120"
            ctx.records[case] = {"features": {"z": z}, "T": 120}
            sage._value({"case": case, "mint": "m", "T": 120, "p_grad": 0.05, "ev_pred": -0.07})
            bucket.append(sage.cache.pop(case)["action"])
    assert hi.count("enter") > 0.8 * len(hi) and lo.count("enter") == 0


def test_a_real_edge_in_the_tail_is_not_believed_before_the_evidence_exists(tmp_path):
    """The price of the winner's-curse guard: with few past calls that optimistic, the learner keeps watching instead of entering."""
    ctx, sage = _sage(tmp_path)
    rng = np.random.default_rng(6)
    _feed(ctx, sage, rng, 1200, signal=0.15)
    acts = []
    for i in range(1200, 1500):
        case = f"e{i}:120"
        ctx.records[case] = {"features": {"z": 2.4}, "T": 120}
        sage._value({"case": case, "mint": "m", "T": 120, "p_grad": 0.05, "ev_pred": -0.07})
        acts.append(sage.cache.pop(case)["action"])
    assert acts.count("enter") == 0


def test_learner_off_defers_to_the_fixed_gate(tmp_path):
    ctx, sage = _sage(tmp_path)
    ctx.policy.policy["learner"]["enabled"] = False
    ctx.records["x:120"] = {"features": {"z": 1.0}, "T": 120}
    sage._value({"case": "x:120", "mint": "m", "T": 120, "p_grad": 0.05, "ev_pred": -0.07})
    assert "x:120" not in sage.cache and sage.counts.get("enter", 0) == 0       # it did not even try to value it


def test_probe_draws_are_reproducible_for_a_seed(tmp_path):
    outs = []
    for k in range(2):
        ctx, sage = _sage(tmp_path / str(k), seed=11)
        outs.append(_feed(ctx, sage, np.random.default_rng(9), 1500, signal=0.0))
    assert outs[0] == outs[1]


# ---- lives -------------------------------------------------------------------------------------------------------
def test_the_desk_dies_when_it_cannot_fund_a_position_and_starts_a_new_life_keeping_what_it_learned(tmp_path):
    ctx = build_desk(mode="replay", data_dir=tmp_path, sol_usd=SOL, log_bus=False, t0=1_800_000_000.0)
    d, sage = ctx.agents["D.A.R.W.I.N"], ctx.agents["S.A.G.E"]
    sage.models[120].n = 777                                                    # something learned
    ctx.broker.cash = 10.0                                                      # far below the ruin level, nothing open
    d.on_tick(ctx.now())
    sleeve = ctx.policy.policy["sleeve_start_usd"]
    assert d.life == 2 and abs(ctx.equity() - sleeve) < 1e-6
    assert d.lives[0]["died_t"] is not None and d.lives[1]["died_t"] is None
    assert sage.models[120].n == 777                                            # learning survives death
    assert ctx.broker.start_usd > sleeve                                        # refills are tracked, so PnL stays honest


def test_no_death_while_a_position_is_open(tmp_path):
    ctx = build_desk(mode="replay", data_dir=tmp_path, sol_usd=SOL, log_bus=False, t0=1_800_000_000.0)
    d = ctx.agents["D.A.R.W.I.N"]
    ctx.broker.buy("c:120", "MINTXXXXXX", "TST", 4.0, 3e-8, 30.0, ctx.now(), stop_pct=0.3)    # a real open position
    ctx.broker.cash = 10.0                                                       # little cash left, but a position is still live
    assert ctx.broker.positions
    d.on_tick(ctx.now())
    assert d.life == 1


# ---- the whole desk, end to end -------------------------------------------------------------------------------------
def _falling(n=30):
    toks = []
    for i in range(n):
        t = make_token(f"FALL{i:06d}", 1_800_000_000.0 + i * 900, drift=-0.03)
        t.meta["creator_id"] = 500 + i
        toks.append(FakeCT(t))
    return toks


def _run(tmp_path, profile, learner_off=True):
    toks = _falling()
    ctx = build_desk(mode="replay", data_dir=tmp_path, sol_usd=SOL, log_bus=False, t0=toks[0].state.created_ts - 5, profile=profile)
    p = ctx.policy.policy
    if learner_off:                                                             # force it to trade so the caps and halts are what is tested
        p["learner"]["enabled"] = False
        p["entry"]["launch"].update({"max_anomaly": 10.0, "max_copycat_sim": 10.0, "reject_degraded": False})
        p["entry"]["launch"]["use_pgrad_gate"] = False
        p["redteam"]["enabled"] = False
        p["limits"]["max_open_per_category"] = 99
    ctx.raise_errors = True
    ReplayEngine(ctx, FakeSource(toks), BAR_ORDER).run()
    return ctx


def test_explore_profile_keeps_trading_through_losses_and_never_exceeds_the_size_cap(tmp_path):
    ctx = _run(tmp_path, "explore")
    assert len(ctx.broker.closed) >= 5
    assert not ctx.flags.get("halted")
    cap = 0.08 * ctx.broker.start_usd + 0.01
    assert all(f.usd <= cap for f in ctx.broker.fills if f.side == "buy")        # mood and S.A.G.E only ever shrink a position


def test_a_losing_run_makes_the_desk_afraid_smaller_and_makes_it_cool_off(tmp_path):
    ctx = _run(tmp_path, "explore")
    aff = ctx.agents["D.A.R.W.I.N"].affect
    hist = list(aff.history)
    assert aff.cooldown_until > 0 and max(h[4] for h in hist) == 1.0              # frustration peaked: the streak triggered a cooling-off
    assert max(h[3] for h in hist) > 0.3                                          # fear rose with the drawdown
    declined = [r for r in ctx.records.values() if any("cooling off" in x for x in (r.get("proposal") or {}).get("reasons", []))]
    assert declined, "a candidate arrived during the cooling-off and must have been declined for that reason"


def test_guarded_profile_does_halt_so_the_comparison_is_real(tmp_path):
    hot = _run(tmp_path / "e", "explore")
    cold = _run(tmp_path / "g", "guarded")
    assert hot.equity() < 0.9 * hot.broker.start_usd, "scenario must lose >10% or this test proves nothing"
    assert len(cold.broker.closed) < len(hot.broker.closed)                      # the v0.5 halt stops trading; explore does not


def test_the_whole_desk_replay_is_deterministic_with_the_learner_on(tmp_path):
    a = _run(tmp_path / "a", "explore", learner_off=False)
    b = _run(tmp_path / "b", "explore", learner_off=False)
    assert [round(c["ret_net"], 12) for c in a.broker.closed] == [round(c["ret_net"], 12) for c in b.broker.closed]
    assert a.agents["S.A.G.E"].counts == b.agents["S.A.G.E"].counts


def test_snapshot_carries_the_minds_block_and_every_bus_message_was_valid(tmp_path):
    ctx = _run(tmp_path, "explore", learner_off=False)
    snap = ctx.agents["J.A.R.V.I.S"].snapshot()
    m = snap["minds"]
    assert {"affect", "ledger", "lives", "life"} <= set(m["darwin"]) and "decisions" in m["sage"] and m["profile"] == "explore"
    assert ctx.bus.dropped == 0                                                  # no agent sent a malformed message


def test_scan_stage_never_shows_a_negative_pass_count(tmp_path):
    ctx = _run(tmp_path, "explore")
    ctx.funnel["checked"] = 2
    ctx.funnel["rejected_inactive"] = 5            # what the live runner's pre-filter used to produce
    stages = ctx.agents["J.A.R.V.I.S"].snapshot(light=True)["pipeline"]["stages"]
    scan = stages[0]
    assert scan["pass"] >= 0 and scan["pass"] <= scan["in"]
