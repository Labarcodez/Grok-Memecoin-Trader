import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import swarm  # noqa: E402,F401  (puts ml/ on the path)
