"""Where API keys come from, and how they are kept out of everything the desk writes.

The repo is public and `data/state.json` is published to a public branch by the GitHub workflow, so a key must never reach a file
the desk writes, a log line, a commit or an exception message. Rules:

* Keys are read only from the environment or from local, git-ignored files (`.env`, `helius.env`, `*.key`).
* Every key that is loaded is registered here; `scrub()` replaces it, and any `api-key=...` query value, with `***`.
* `scrub()` is applied to feed errors and to the state file just before it is written (see jarvis.write).
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

_REGISTERED: set[str] = set()
_KEY_QS = re.compile(r"(api[-_]?key=)[^&\s\"'<>]+", re.I)


def register(value: str | None) -> None:
    if value and len(value) >= 8:
        _REGISTERED.add(value)


def scrub(text) -> str:
    s = str(text)
    for v in _REGISTERED:
        s = s.replace(v, "***")
    return _KEY_QS.sub(r"\1***", s)


def scrub_json_text(text: str) -> str:
    """Same as scrub() but for a serialized JSON document (cheap no-op when nothing is registered)."""
    if not _REGISTERED and "api" not in text.lower():
        return text
    return scrub(text)


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith(("#", ";", "REM ", "rem ")) or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip().removeprefix("export ").strip(), v.strip().strip("'\"")
            if k:
                out[k] = v
    except OSError:
        pass
    return out


def load_local_env(extra_dirs: list[Path] | None = None) -> list[str]:
    """Load KEY=VALUE pairs from local files into os.environ without overriding anything already set. Returns the files used."""
    import swarm
    here = Path(swarm.__file__).resolve().parent.parent
    dirs = [Path.cwd(), here] + list(extra_dirs or [])
    seen, used = set(), []
    for d in dirs:
        for name in ("helius.env", "llm.env", ".env"):
            p = (d / name).resolve()
            if p in seen or not p.is_file():
                continue
            seen.add(p)
            vals = _parse_env_file(p)
            if vals:
                used.append(str(p))
            for k, v in vals.items():
                os.environ.setdefault(k, v)
    return used


def helius_key() -> str | None:
    """HELIUS_API_KEY, or the api-key query value of HELIUS_RPC_URL / HELIUS_WS_URL. The key is registered for scrubbing."""
    k = (os.environ.get("HELIUS_API_KEY") or "").strip()
    if not k:
        for var in ("HELIUS_RPC_URL", "HELIUS_WS_URL"):
            u = (os.environ.get(var) or "").strip()
            if u:
                try:
                    vals = parse_qs(urlparse(u).query).get("api-key")
                except ValueError:
                    vals = None
                if vals:
                    k = vals[0]
                    break
    if k:
        register(k)
        return k
    return None
