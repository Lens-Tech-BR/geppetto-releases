"""release_guard.py: nunca republicar uma versão com binários diferentes."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("release_guard", ROOT / "packaging" / "release_guard.py")
guard = importlib.util.module_from_spec(_spec)
sys.modules["release_guard"] = guard
_spec.loader.exec_module(guard)


def _file(tmp_path: Path, name: str, data: bytes) -> Path:
    p = tmp_path / name
    p.write_bytes(data)
    return p


def _asset(name: str, data: bytes) -> dict:
    return {"name": name, "digest": "sha256:" + hashlib.sha256(data).hexdigest()}


def _assets_json(tmp_path: Path, assets: list[dict]) -> Path:
    p = tmp_path / "remote.json"
    p.write_text(json.dumps({"assets": assets}), encoding="utf-8")
    return p


def test_new_file_is_uploaded(tmp_path, capsys):
    f = _file(tmp_path, "Geppetto-Setup-1.0.0.exe", b"x")
    rc = guard.main(["--tag", "v1.0.0", "--assets", str(_assets_json(tmp_path, [])), str(f)])
    assert rc == 0
    assert capsys.readouterr().out.split() == [str(f)]


def test_same_digest_is_skipped(tmp_path, capsys):
    f = _file(tmp_path, "a.dmg", b"abc")
    rc = guard.main(["--tag", "v1.0.0", "--assets", str(_assets_json(tmp_path, [_asset("a.dmg", b"abc")])), str(f)])
    out = capsys.readouterr()
    assert rc == 0
    assert out.out.strip() == ""
    assert "pulando" in out.err


def test_different_digest_fails_with_actionable_message(tmp_path, capsys):
    f = _file(tmp_path, "a.dmg", b"novo")
    rc = guard.main(["--tag", "v1.0.0", "--assets", str(_assets_json(tmp_path, [_asset("a.dmg", b"velho")])), str(f)])
    err = capsys.readouterr().err
    assert rc == 1
    assert "v1.0.0 já foi publicada com outros binários" in err
    assert "suba uma nova versão" in err


def test_mixed_new_and_same(tmp_path, capsys):
    same = _file(tmp_path, "a.dmg", b"abc")
    new = _file(tmp_path, "SHA256SUMS-macos.txt", b"sums")
    rc = guard.main(["--tag", "v1", "--assets", str(_assets_json(tmp_path, [_asset("a.dmg", b"abc")])),
                     str(same), str(new)])
    assert rc == 0
    assert capsys.readouterr().out.split() == [str(new)]


def test_release_does_not_exist_uploads_everything(tmp_path, capsys):
    a = _file(tmp_path, "a.dmg", b"1")
    b = _file(tmp_path, "b.exe", b"2")
    rc = guard.main(["--tag", "v1", "--no-release", str(a), str(b)])
    assert rc == 0
    assert capsys.readouterr().out.split() == [str(a), str(b)]


def test_missing_local_file_is_usage_error(tmp_path, capsys):
    rc = guard.main(["--tag", "v1", "--no-release", str(tmp_path / "nao-existe.dmg")])
    assert rc == 2
    assert "não encontrado" in capsys.readouterr().err


def test_remote_asset_without_digest_fails(tmp_path, capsys):
    f = _file(tmp_path, "a.dmg", b"abc")
    rc = guard.main(["--assets", str(_assets_json(tmp_path, [{"name": "a.dmg"}])), str(f)])
    assert rc == 1
    assert "suba uma nova versão" in capsys.readouterr().err


def test_accepts_bare_list_and_bom(tmp_path):
    p = tmp_path / "r.json"
    p.write_text(json.dumps([_asset("a", b"1")]), encoding="utf-8-sig")
    assert guard.main(["--assets", str(p), str(_file(tmp_path, "a", b"1"))]) == 0


def test_invalid_json_is_usage_error(tmp_path, capsys):
    p = tmp_path / "r.json"
    p.write_text("nope", encoding="utf-8")
    assert guard.main(["--assets", str(p), str(_file(tmp_path, "a", b"1"))]) == 2
    with pytest.raises(SystemExit):
        guard.main(["a"])  # sem --assets/--no-release
