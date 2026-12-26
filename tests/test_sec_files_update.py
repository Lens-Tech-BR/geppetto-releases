"""Testes de segurança de arquivos (0600/0700), limpeza de sessões, logging e allowlist de update."""

import logging
import copy
import os
import stat
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

from geppetto_app import desktop, licensing, paths, secure_fs, update
from geppetto_app.history import TaskHistory
from geppetto_app.manager import Manager
from geppetto_app.settings import SettingsStore
from tests.test_desktop_app import FakeTerminal
from tests.test_update import GITHUB, KEYS, FakeManager, Recorder, signed

POSIX_ONLY = pytest.mark.skipif(os.name != "posix", reason="permissões POSIX 0600/0700 não se aplicam ao Windows")


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _fake_bins(tmp_path: Path, monkeypatch, names: tuple[str, ...]) -> None:
    # isola o estado: nunca tocar o ~/.geppetto real (o prune apaga pastas de sessão)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "gep-home"))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    suffix = ".exe" if sys.platform == "win32" else ""
    for name in names:
        exe = bin_dir / f"{name}{suffix}"
        exe.write_bytes(b"")
        exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    from geppetto_app import terminal
    monkeypatch.setattr(terminal, "fresh_path", lambda: os.environ["PATH"])


def _multi_cli_settings() -> dict:
    """Claude + codex + gemini como orquestradores/executores (perfis reais de `AppSettings`)."""
    from geppetto_app.settings import PRESETS, AppSettings, General, Profile

    presets = {p.id: copy.deepcopy(p) for p in PRESETS}
    profiles = [Profile(id=i, provider=i, model="default", label=i.title()) for i in ("claude", "codex", "gemini")]
    return AppSettings(
        providers=[presets["claude"], presets["codex"], presets["gemini"]],
        orchestrators=list(profiles), executors=list(profiles),
        general=General(default_orchestrator="claude"),
    ).to_dict()


# ------------------------------------------------------------------ unit: secure_fs
@POSIX_ONLY
def test_secure_fs_posix_modes_and_atomicity(tmp_path: Path, monkeypatch):
    priv_dir = secure_fs.ensure_private_dir(tmp_path / "priv" / "nested")
    assert _mode(priv_dir) == 0o700

    target = priv_dir / "secret.json"
    secure_fs.write_private_text(target, "segredo-1")
    assert target.read_text(encoding="utf-8") == "segredo-1"
    assert _mode(target) == 0o600
    assert list(priv_dir.glob("*.tmp")) == []

    # Falha em os.replace preserva conteúdo anterior e não deixa temporário
    def boom(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        secure_fs.write_private_text(target, "segredo-2")
    assert target.read_text(encoding="utf-8") == "segredo-1"
    assert list(priv_dir.glob("*.tmp")) == []


@POSIX_ONLY
def test_chmod_private_existing_and_missing(tmp_path: Path):
    f = tmp_path / "data.db"
    f.write_text("x", encoding="utf-8")
    os.chmod(f, 0o644)
    secure_fs.chmod_private(f)
    assert _mode(f) == 0o600

    # Arquivo inexistente não levanta exceção
    secure_fs.chmod_private(tmp_path / "missing.db")


def test_secure_fs_windows_noop(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(secure_fs.sys, "platform", "win32")
    d = secure_fs.ensure_private_dir(tmp_path / "win_dir")
    assert d.is_dir()
    f = d / "cfg.json"
    secure_fs.write_private_text(f, "ok")
    assert f.read_text(encoding="utf-8") == "ok"
    secure_fs.chmod_private(f)
    secure_fs.chmod_private(d / "missing")


# ------------------------------------------------------------------ unit: history.sqlite
@POSIX_ONLY
def test_history_sqlite_and_wal_shm_are_0600(tmp_path: Path):
    db_path = tmp_path / "history.sqlite"
    hist = TaskHistory(db_path)
    hist.record({
        "agent_id": "ag_1", "workspace_id": "ws_1", "executor": "claude",
        "provider": "claude", "model": "default", "task_type": "code",
        "difficulty": "low", "title": "t", "reason": "r", "retry_of": "",
        "outcome": "done", "corrections": 0, "created_at": 1.0,
        "started_at": 1.0, "finished_at": 2.0, "duration_s": 1.0,
        "cost_usd": 0.01, "tokens_in": 10, "tokens_out": 5,
    })
    assert _mode(db_path) == 0o600
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{db_path}{suffix}")
        if sidecar.exists():
            assert _mode(sidecar) == 0o600


# ------------------------------------------------------------------ unit: update allowlist
@pytest.mark.usefixtures("remote_api_enabled")
def test_update_allowlist_positive_and_bypass(monkeypatch):
    monkeypatch.delenv("GEPPETTO_API_URL", raising=False)
    api_host = urlsplit(licensing.api_base()).hostname

    allowed = [
        "https://github.com/Lens-Tech-BR/geppetto-releases/releases",
        "https://github.com/Lens-Tech-BR/geppetto-releases/releases/download/v1.0.0/Geppetto.dmg",
        f"https://{api_host}/downloads/Geppetto-1.0.0.dmg",
        f"https://{api_host}:443/downloads/Geppetto-1.0.0.dmg",
    ]
    for url in allowed:
        assert update._allowed_download_url(url) is True, url

    blocked = [
        "http://github.com/Lens-Tech-BR/geppetto-releases/releases/download/v1.0.0/Geppetto.dmg",
        "https://user@github.com/Lens-Tech-BR/geppetto-releases/releases/download/v1.0.0/Geppetto.dmg",
        "https://user:pass@github.com/Lens-Tech-BR/geppetto-releases/releases/download/v1.0.0/Geppetto.dmg",
        "https://github.com:8443/Lens-Tech-BR/geppetto-releases/releases/download/v1.0.0/Geppetto.dmg",
        "https://github.com.evil.com/Lens-Tech-BR/geppetto-releases/releases/download/v1.0.0/Geppetto.dmg",
        "https://evilgithub.com/Lens-Tech-BR/geppetto-releases/releases/download/v1.0.0/Geppetto.dmg",
        "https://github.com/evil/geppetto-releases/releases/download/v1.0.0/Geppetto.dmg",
        "https://github.com/Lens-Tech-BR/geppetto-releases/../evil/Geppetto.dmg",
        "https://dl.geppetto.example/Geppetto-1.0.0.dmg",
        "javascript:alert(1)",
        "",
        None,
    ]
    for url in blocked:
        assert update._allowed_download_url(url) is False, url


# ------------------------------------------------------------------ integration: Manager + claude/codex/gemini
@POSIX_ONLY
async def test_manager_session_files_permissions_cleanup_and_reopen(tmp_path: Path, monkeypatch):
    _fake_bins(tmp_path, monkeypatch, ("claude", "codex", "gemini"))
    FakeTerminal.instances.clear()

    store = SettingsStore(paths.home_dir() / "app.json")
    store.save(_multi_cli_settings())
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="secret-tok",
                  terminal_factory=FakeTerminal, state_path=paths.home_dir() / "workspaces.json")
    await mgr.start(restore=False)

    cwd = tmp_path / "proj"
    cwd.mkdir()

    ws_claude = await mgr.create_workspace("ClaudeWS", str(cwd), orchestrator_profile="claude")
    ws_codex = await mgr.create_workspace("CodexWS", str(cwd), orchestrator_profile="codex")
    ws_gemini = await mgr.create_workspace("GeminiWS", str(cwd), orchestrator_profile="gemini")

    assert _mode(paths.home_dir()) == 0o700
    assert _mode(paths.sessions_dir()) == 0o700
    assert _mode(paths.home_dir() / "app.json") == 0o600
    assert _mode(paths.home_dir() / "workspaces.json") == 0o600

    mgr._add_to_ledger(1.25)
    assert _mode(paths.home_dir() / "usage-ledger.json") == 0o600

    # Arquivos gerados em sessions/ag_* para claude e gemini devem ser 0600 em pasta 0700
    claude_dir = paths.sessions_dir() / ws_claude.orchestrator_id
    gemini_dir = paths.sessions_dir() / ws_gemini.orchestrator_id
    assert _mode(claude_dir) == 0o700
    assert _mode(claude_dir / "settings.json") == 0o600
    assert _mode(claude_dir / "mcp.json") == 0o600
    assert _mode(gemini_dir) == 0o700
    assert _mode(gemini_dir / "gemini-settings.json") == 0o600

    # close_workspace remove pastas de sessão após kill
    await mgr.close_workspace(ws_claude.id)
    await mgr.close_workspace(ws_codex.id)
    await mgr.close_workspace(ws_gemini.id)
    assert not claude_dir.exists()
    assert not gemini_dir.exists()

    # Retomar/reabrir continua funcionando e regenera arquivos com 0600
    await mgr.resume_workspace(ws_claude.id)
    await mgr.resume_workspace(ws_codex.id)
    await mgr.resume_workspace(ws_gemini.id)
    assert (claude_dir / "settings.json").is_file()
    assert _mode(claude_dir / "settings.json") == 0o600
    assert (gemini_dir / "gemini-settings.json").is_file()
    assert _mode(gemini_dir / "gemini-settings.json") == 0o600

    await mgr.shutdown()


async def test_manager_prunes_stale_sessions_safely(tmp_path: Path, monkeypatch):
    _fake_bins(tmp_path, monkeypatch, ("claude",))
    FakeTerminal.instances.clear()

    sdir = paths.sessions_dir()
    stale = sdir / "ag_stale"
    stale.mkdir()
    (stale / "settings.json").write_text("{}", encoding="utf-8")
    old_ts = time.time() - (8 * 24 * 3600)
    os.utime(stale, (old_ts, old_ts))

    recent = sdir / "ag_recent"
    recent.mkdir()

    # Cria pasta fora de sessions/ e symlink dentro de sessions/ apontando para ela
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    link = sdir / "ag_symlink"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pass

    # Cria um agente persistido antigo cujo diretório NÃO deve ser apagado
    store = SettingsStore(paths.home_dir() / "app.json")
    store.save(_multi_cli_settings())
    cwd = tmp_path / "proj"
    cwd.mkdir()

    mgr1 = Manager(store, base_url="http://127.0.0.1:1", token="tok",
                   terminal_factory=FakeTerminal, state_path=paths.home_dir() / "workspaces.json")
    await mgr1.start(restore=False)
    ws = await mgr1.create_workspace("LiveWS", str(cwd), orchestrator_profile="claude")
    live_dir = sdir / ws.orchestrator_id
    os.utime(live_dir, (old_ts, old_ts))
    await mgr1.shutdown()

    # Novo Manager restaurando estado faz o prune na inicialização
    mgr2 = Manager(store, base_url="http://127.0.0.1:1", token="tok",
                   terminal_factory=FakeTerminal, state_path=paths.home_dir() / "workspaces.json")
    await mgr2.start(restore=True)

    assert not stale.exists()
    assert recent.is_dir()
    assert live_dir.is_dir()
    assert outside.is_dir() and (outside / "keep.txt").is_file()

    await mgr2.shutdown()


# ------------------------------------------------------------------ integration: check_for_updates
@pytest.mark.usefixtures("remote_api_enabled")
async def test_check_for_updates_rejects_unlisted_download_url_without_fallback(monkeypatch):
    monkeypatch.setattr(licensing, "load_public_keys", lambda: KEYS)
    monkeypatch.setattr(update, "platform_tag", lambda: "macos-arm64")
    rec = Recorder(
        api=signed(download_url="https://github.com.evil.com/Lens-Tech-BR/geppetto-releases/releases/v1.0.0/x.dmg"),
        github=lambda _r: httpx.Response(200, json=GITHUB),
    )
    mgr = FakeManager()
    async with httpx.AsyncClient(transport=httpx.MockTransport(rec)) as client:
        await update.check_for_updates(mgr, client=client, once=True)
    assert mgr.latest_update is None
    assert mgr.messages == []
    assert len(rec.requests) == 1  # sem fallback para o GitHub


# ------------------------------------------------------------------ integration: logging
def test_configure_logging_rotating_0600_and_httpx_warning(tmp_path: Path):
    root = logging.getLogger()
    old_handlers = list(root.handlers)
    old_level = root.level
    old_httpx = logging.getLogger("httpx").level
    old_httpcore = logging.getLogger("httpcore").level
    try:
        log_file = tmp_path / "logs" / "app.log"
        handler = desktop.configure_logging(log_file)
        assert isinstance(handler, RotatingFileHandler)
        assert handler.maxBytes == 2 * 1024 * 1024
        assert handler.backupCount == 5
        assert logging.getLogger("httpx").level == logging.WARNING
        assert logging.getLogger("httpcore").level == logging.WARNING
        if os.name == "posix":
            assert _mode(log_file) == 0o600
    finally:
        for h in list(root.handlers):
            h.close()
        root.handlers = old_handlers
        root.setLevel(old_level)
        logging.getLogger("httpx").setLevel(old_httpx)
        logging.getLogger("httpcore").setLevel(old_httpcore)
