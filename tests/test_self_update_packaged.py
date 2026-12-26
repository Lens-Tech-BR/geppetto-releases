"""E2E opcional do update in-app com o app EMPACOTADO (`dist/Geppetto.app`, só macOS).

Prova que o `geppetto-helper apply-update` congelado funciona rodando de DENTRO do bundle que ele
renomeia (PyInstaller não pode depender de arquivos sob demanda do caminho antigo).
"""

from __future__ import annotations

import json
import plistlib
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from geppetto_app import self_update

ROOT = Path(__file__).resolve().parent.parent
DIST_APP = ROOT / "dist" / "Geppetto.app"

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or not (DIST_APP / "Contents" / "MacOS" / "geppetto-helper").exists(),
    reason="precisa do macOS e de dist/Geppetto.app (packaging/build.py)",
)

NEW_VERSION = "99.0.0"


def _run(*argv: str, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=600, **kw)  # noqa: S603 - teste


def _version(app: Path) -> str:
    with open(app / "Contents" / "Info.plist", "rb") as fh:
        info = plistlib.load(fh)
    return info.get("GeppettoVersion") or info["CFBundleShortVersionString"]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("GEPPETTO_HOME", str(home))
    apps = tmp_path / "apps"
    apps.mkdir()
    target = apps / "Geppetto.app"
    assert _run("ditto", str(DIST_APP), str(target)).returncode == 0
    new_dir = tmp_path / "new"
    new_dir.mkdir()
    new_app = new_dir / "Geppetto.app"
    assert _run("ditto", str(DIST_APP), str(new_app)).returncode == 0
    plist_path = new_app / "Contents" / "Info.plist"
    with open(plist_path, "rb") as fh:
        data = plistlib.load(fh)
    data["GeppettoVersion"] = data["CFBundleShortVersionString"] = data["CFBundleVersion"] = NEW_VERSION
    with open(plist_path, "wb") as fh:
        plistlib.dump(data, fh)
    assert _run("codesign", "--force", "--deep", "-s", "-", str(new_app)).returncode == 0
    dmg = tmp_path / "Geppetto-99.0.0.dmg"
    res = _run("hdiutil", "create", "-srcfolder", str(new_dir), "-format", "UDZO", "-quiet", str(dmg))
    assert res.returncode == 0, res.stderr
    return {"home": home, "target": target, "dmg": dmg}


def _apply(target: Path, staged: Path, home: Path) -> subprocess.CompletedProcess:
    sleeper = subprocess.Popen(["sleep", "3"])  # noqa: S603,S607 - dummy "app" que vai sair
    # reaper: sem ele o `sleep` vira zumbi e `kill(pid, 0)` continua dizendo que está vivo
    threading.Thread(target=sleeper.wait, daemon=True).start()
    try:
        return _run(str(target / "Contents" / "MacOS" / "geppetto-helper"), "apply-update",
                    "--pid", str(sleeper.pid), "--staged", str(staged), "--target", str(target),
                    "--no-relaunch", env={"PATH": "/usr/bin:/bin", "GEPPETTO_HOME": str(home)})
    finally:
        sleeper.wait()


def test_packaged_helper_applies_update_from_inside_renamed_bundle(env):
    target, home = env["target"], env["home"]
    old_version = _version(target)
    staged = self_update.prepare_macos(env["dmg"], NEW_VERSION, target, current_version=old_version)
    assert staged.is_dir()
    started = time.monotonic()
    res = _apply(target, staged, home)
    assert res.returncode == 0, res.stderr
    assert time.monotonic() - started >= 2  # esperou o PID sair
    assert _version(target) == NEW_VERSION
    assert _run("codesign", "--verify", "--deep", "--strict", str(target)).returncode == 0
    assert not [p for p in target.parent.iterdir() if p.name != "Geppetto.app"]  # sem .old-*/.update-*
    last = json.loads((home / "updates" / "last.json").read_text())
    assert last["ok"] is True and last["to"] == NEW_VERSION and last["from"] == old_version


def test_packaged_helper_rolls_back_with_missing_staged(env):
    target, home = env["target"], env["home"]
    before = _version(target)
    res = _apply(target, target.parent / ".Geppetto.app.update-99.0.0", home)
    assert res.returncode == 1
    assert _version(target) == before
    assert _run("codesign", "--verify", "--deep", "--strict", str(target)).returncode == 0
    assert not [p for p in target.parent.iterdir() if p.name != "Geppetto.app"]
    last = json.loads((home / "updates" / "last.json").read_text())
    assert last["ok"] is False and last["error"] == "apply_failed"
