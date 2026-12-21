"""Small statistics helpers: cluster bootstrap, paired differences, calibration metrics."""
from __future__ import annotations

import numpy as np


def _adaptive_B(m: int, budget: float = 3e6, lo: int = 400, hi: int = 2000) -> int:
    """Bootstrap replicates: 2000 for small samples, fewer when the (B x clusters) index matrix would get large."""
    return int(min(hi, max(lo, budget / max(m, 1))))


def cluster_bootstrap_mean(x, clusters, B: int | None = None, alpha: float = 0.05, seed: int = 11) -> dict:
    """Mean of ``x`` with a percentile CI from resampling whole clusters (creators), because several launches from one creator are
    not independent. Returns {mean, lo, hi, n, n_clusters}."""
    x = np.asarray(x, float)
    n = len(x)
    if n == 0:
        return {"mean": None, "lo": None, "hi": None, "n": 0, "n_clusters": 0}
    uniq, inv = np.unique(np.asarray(clusters, dtype=object).astype(str), return_inverse=True)
    S = np.bincount(inv, weights=x)
    N = np.bincount(inv).astype(float)
    m = len(uniq)
    B = _adaptive_B(m) if B is None else B
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, m, size=(B, m))
    means = S[idx].sum(1) / N[idx].sum(1)
    lo, hi = np.quantile(means, [alpha / 2, 1 - alpha / 2])
    return {"mean": float(x.mean()), "lo": float(lo), "hi": float(hi), "n": int(n), "n_clusters": int(m)}


def paired_bootstrap_diff(a, b, B: int = 4000, alpha: float = 0.05, seed: int = 13) -> dict:
    """CI of mean(a - b) for paired samples (same candidates under two rules)."""
    d = np.asarray(a, float) - np.asarray(b, float)
    d = d[np.isfinite(d)]
    n = len(d)
    if n < 2:
        return {"mean": None, "lo": None, "hi": None, "n": n}
    rng = np.random.default_rng(seed)
    means = d[rng.integers(0, n, size=(B, n))].mean(1)
    lo, hi = np.quantile(means, [alpha / 2, 1 - alpha / 2])
    return {"mean": float(d.mean()), "lo": float(lo), "hi": float(hi), "n": int(n)}


def diff_of_means(x, cx, y, cy, B: int | None = None, alpha: float = 0.05, seed: int = 17) -> dict:
    """CI of mean(x) - mean(y) for two independent samples, each resampled by cluster."""
    def parts(v, c):
        v = np.asarray(v, float)
        u, inv = np.unique(np.asarray(c, dtype=object).astype(str), return_inverse=True)
        return np.bincount(inv, weights=v), np.bincount(inv).astype(float)
    if len(x) == 0 or len(y) == 0:
        return {"mean": None, "lo": None, "hi": None}
    Sx, Nx = parts(x, cx)
    Sy, Ny = parts(y, cy)
    B = _adaptive_B(max(len(Sx), len(Sy))) if B is None else B
    rng = np.random.default_rng(seed)
    ix = rng.integers(0, len(Sx), size=(B, len(Sx)))
    iy = rng.integers(0, len(Sy), size=(B, len(Sy)))
    d = Sx[ix].sum(1) / Nx[ix].sum(1) - Sy[iy].sum(1) / Ny[iy].sum(1)
    lo, hi = np.quantile(d, [alpha / 2, 1 - alpha / 2])
    return {"mean": float(np.mean(x) - np.mean(y)), "lo": float(lo), "hi": float(hi)}


def logloss(p, y, eps: float = 1e-6) -> np.ndarray:
    p = np.clip(np.asarray(p, float), eps, 1 - eps)
    y = np.asarray(y, float)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def platt_apply(p_raw, a: float, b: float) -> np.ndarray:
    p = np.clip(np.asarray(p_raw, float), 1e-6, 1 - 1e-6)
    z = a * np.log(p / (1 - p)) + b
    return 1 / (1 + np.exp(-z))


def platt_fit(p_raw, y) -> tuple[float, float]:
    from sklearn.linear_model import LogisticRegression
    p = np.clip(np.asarray(p_raw, float), 1e-6, 1 - 1e-6)
    z = np.log(p / (1 - p)).reshape(-1, 1)
    lr = LogisticRegression(C=1e4, max_iter=500).fit(z, np.asarray(y, int))
    return float(lr.coef_[0, 0]), float(lr.intercept_[0])


def psi(expected_quantiles, actual) -> float:
    """Population stability index of ``actual`` against a reference distribution given by its 101 quantiles."""
    q = np.asarray(expected_quantiles, float)
    edges = np.unique(q[[0, 10, 25, 50, 75, 90, 99, 100]])
    if len(edges) < 3:
        return 0.0
    edges[0], edges[-1] = -np.inf, np.inf
    ref_w = np.diff(np.searchsorted(q, edges, side="right") / len(q))
    ref_w = np.clip(ref_w, 1e-4, None)
    act = np.histogram(np.asarray(actual, float), bins=edges)[0] / max(len(actual), 1)
    act = np.clip(act, 1e-4, None)
    ref_w = ref_w / ref_w.sum()
    act = act / act.sum()
    return float(np.sum((act - ref_w) * np.log(act / ref_w)))
