"""Every module of the swarm must import from a clean checkout.

A bare `live/` rule in .gitignore once kept ml/mememl/live/ out of the repository, so the live loop worked on the
machine that built it and failed on every fresh clone while the unit tests (which never touch the network code) stayed green.
"""
import importlib
import pkgutil
from pathlib import Path

import swarm

ROOT = Path(__file__).resolve().parents[1]


def test_every_swarm_module_imports():
    failed = {}
    for m in pkgutil.walk_packages(swarm.__path__, "swarm."):
        if m.name.endswith("__main__"):
            continue
        try:
            importlib.import_module(m.name)
        except Exception as e:  # noqa: BLE001
            failed[m.name] = repr(e)
    assert not failed, failed


def test_vendored_live_package_is_tracked_not_ignored():
    live = ROOT / "ml" / "mememl" / "live"
    for name in ("__init__.py", "adapt.py", "features.py", "geckoterminal.py", "pipeline.py"):
        assert (live / name).is_file(), f"missing {live / name}"
    ignore = (ROOT / ".gitignore").read_text().splitlines()
    assert "live/" not in [l.strip() for l in ignore], "a bare live/ rule hides ml/mememl/live from git"


def test_replace_retry_waits_for_a_reader_to_let_go(tmp_path, monkeypatch):
    """Windows raises PermissionError while another process has the target open; the writer must try again."""
    import os
    from swarm import fsutil

    src, dst = tmp_path / "a.tmp", tmp_path / "a.json"
    src.write_text("new")
    dst.write_text("old")
    real, calls = os.replace, {"n": 0}

    def flaky(a, b):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("in use")
        return real(a, b)

    monkeypatch.setattr(fsutil.os, "replace", flaky)
    monkeypatch.setattr(fsutil.time, "sleep", lambda s: None)
    fsutil.replace_retry(src, dst)
    assert dst.read_text() == "new" and calls["n"] == 3


def test_replace_retry_gives_up_and_raises(tmp_path, monkeypatch):
    import pytest
    from swarm import fsutil

    monkeypatch.setattr(fsutil.os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError("locked")))
    monkeypatch.setattr(fsutil.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        fsutil.replace_retry(tmp_path / "x", tmp_path / "y", tries=3)
