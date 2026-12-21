"""Night Sniper swarm: a network of cooperating ML / LLM agents that paper-trade Solana memecoins.

PAPER ONLY. Nothing in this package signs a transaction, holds a key, or moves real funds. Every fill is simulated against
observed prices with an explicit cost model (see ``swarm.broker``). The package finds out whether the strategy has an edge;
it does not assume one (see ``swarm.agents.warden``).
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ML = REPO / "ml"  # vendored model runtime (mememl package + trained bundles); see ml/VENDORED_FROM.txt
if str(ML) not in sys.path:
    sys.path.insert(0, str(ML))

__version__ = "2.0.0"
