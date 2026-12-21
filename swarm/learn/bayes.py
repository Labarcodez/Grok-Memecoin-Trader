"""Online Bayesian linear regression with exponential forgetting. Small, deterministic, and fully inspectable: the posterior is two
arrays (``A`` precision, ``b``), so a checkpoint or a pre-trained prior is a handful of numbers, not a model file."""
from __future__ import annotations

import numpy as np


class BayesLin:
    def __init__(self, d: int, prior_mean: np.ndarray, prior_precision: float, noise_sd: float, forget: float = 1.0):
        self.d = d
        self.m0 = np.asarray(prior_mean, float)
        self.lam = float(prior_precision)
        self.s2 = float(noise_sd) ** 2
        self.gamma = float(forget)
        self.G = np.zeros((d, d))            # sum of x x^T (discounted)
        self.h = np.zeros(d)                 # sum of x y   (discounted)
        self.n = 0                           # labels seen (not discounted)
        self.n_eff = 0.0
        self._cache: tuple | None = None
        self.sse = 0.0                       # discounted sum of squared one-step prediction errors (used to learn the noise level)
        self.wt = 0.0

    def _solve(self):
        if self._cache is None:
            A = self.lam * np.eye(self.d) + self.G / self.s2
            b = self.lam * self.m0 + self.h / self.s2
            Ainv = np.linalg.inv(A)
            self._cache = (Ainv @ b, Ainv)
        return self._cache

    def predict(self, x: np.ndarray) -> tuple[float, float]:
        """(mean, sd of the mean): the second number is what is still unknown about the *average* outcome, not the noise of one trade."""
        w, Ainv = self._solve()
        return float(x @ w), float(np.sqrt(max(x @ Ainv @ x, 0.0)))

    def update(self, x: np.ndarray, y: float) -> float:
        mu, _ = self.predict(x)
        err = y - mu
        self.G *= self.gamma
        self.h *= self.gamma
        self.sse = self.gamma * self.sse + err * err
        self.wt = self.gamma * self.wt + 1.0
        self.G += np.outer(x, x)
        self.h += x * y
        self.n += 1
        self.n_eff = self.gamma * self.n_eff + 1.0
        self._cache = None
        if self.n >= 200 and self.n % 100 == 0:            # let the data set the noise level once there is enough of it
            self.s2 = float(np.clip(self.sse / max(self.wt, 1.0), 0.02, 1.0))
        return err

    def weights(self) -> np.ndarray:
        return self._solve()[0]

    def to_json(self) -> dict:
        return {"G": self.G.tolist(), "h": self.h.tolist(), "n": self.n, "n_eff": self.n_eff, "s2": self.s2, "sse": self.sse, "wt": self.wt}

    def load_json(self, d: dict) -> None:
        self.G, self.h = np.asarray(d["G"], float), np.asarray(d["h"], float)
        self.n, self.n_eff, self.s2 = int(d["n"]), float(d["n_eff"]), float(d["s2"])
        self.sse, self.wt = float(d.get("sse", 0.0)), float(d.get("wt", 0.0))
        self._cache = None
