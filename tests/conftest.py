"""
Fixtures globais da suíte.

Nenhum teste pode criar notificação nativa real, bounce do Dock ou flash de janela: a fixture
`_no_native_notifications` (autouse) troca as funções de baixo nível de `geppetto_app/notify.py`
por stubs que só registram a chamada. A lista fica disponível na fixture `sent_notifications`.

Testes que precisam exercitar o backend de verdade (ex.: conferir o comando osascript/powershell/
notify-send gerado) usam `@pytest.mark.real_notify_backend`: os stubs de envio saem, mas o teste é
obrigado a interceptar `subprocess.run` (se não o fizer, uma guarda falha o teste em vez de deixar o
comando chegar ao SO). O pyobjc (AppKit/Foundation/UserNotifications) fica sempre bloqueado e o
bounce do Dock e o flash de janela continuam stubados.
"""

import os
import subprocess
import sys

import pytest

from geppetto_app import notify

_NATIVE_BINARIES = {"osascript", "powershell", "powershell.exe", "pwsh", "notify-send"}
_PYOBJC_MODULES = ("AppKit", "Foundation", "UserNotifications")


@pytest.fixture
def sent_notifications() -> list[tuple[str, tuple, dict]]:
    """Chamadas ao SO interceptadas: `(nome_da_função, args, kwargs)`."""
    return []


@pytest.fixture(autouse=True)
def _no_native_notifications(request, monkeypatch, sent_notifications):
    # Defesa extra: o pyobjc nunca pode entregar uma notificação real (None em sys.modules => ImportError).
    for mod in _PYOBJC_MODULES:
        monkeypatch.setitem(sys.modules, mod, None)

    def stub(name, result):
        def _stub(*args, **kwargs):
            sent_notifications.append((name, args, kwargs))
            return result

        return _stub

    # Sem efeito visual mesmo nos testes que usam o backend real.
    monkeypatch.setattr(notify, "_macos_bounce_dock", stub("_macos_bounce_dock", None))
    monkeypatch.setattr(notify, "_windows_flash", stub("_windows_flash", None))

    if request.node.get_closest_marker("real_notify_backend"):
        real_run = subprocess.run

        def guarded_run(cmd, *args, **kwargs):
            first = cmd[0] if isinstance(cmd, (list, tuple)) and cmd else cmd
            if isinstance(first, (str, os.PathLike)) and os.path.basename(str(first)).lower() in _NATIVE_BINARIES:
                pytest.fail(f"teste real_notify_backend não mockou subprocess.run: {first!r} chegaria ao SO")
            return real_run(cmd, *args, **kwargs)

        monkeypatch.setattr(subprocess, "run", guarded_run)
        return

    monkeypatch.setattr(notify, "_macos_notify", stub("_macos_notify", True))
    monkeypatch.setattr(notify, "_windows_notify", stub("_windows_notify", True))
    monkeypatch.setattr(notify, "_linux_notify", stub("_linux_notify", True))


@pytest.fixture(autouse=True)
def _default_license_is_active(monkeypatch):
    """`create_app` sem `license_manager` não pode ler o `~/.geppetto/license.json` real nem a rede.

    Testes que exercitam o bloqueio por licença passam o próprio `LicenseManager` (o nome importado
    em `test_licensing.py` continua sendo a classe real).
    """
    from geppetto_app import licensing

    class _ActiveLicense(licensing.LicenseManager):
        def status(self, now=None):
            return {"valid": True, "status": "active", "plan": "pro", "exp": 4102444800, "installed": True}

        def warm(self):
            return None

        async def refresh(self, *, force=False, client=None, now=None):
            return False

    monkeypatch.setattr(licensing, "LicenseManager", _ActiveLicense)


@pytest.fixture
def remote_api_enabled(monkeypatch):
    """Liga `features.REMOTE_API_ENABLED` (licença, updates pela API e envio de relatórios).

    O padrão da suíte é o da base aberta (False, coberto por `test_open_mode.py`). Os módulos que testam o
    modo ligado pedem esta fixture com `pytestmark = pytest.mark.usefixtures("remote_api_enabled")`.
    """
    from geppetto_app import features

    monkeypatch.setattr(features, "REMOTE_API_ENABLED", True)


def orchestrator_auth_hook(manager):
    """Hook de `httpx.AsyncClient`: rotas `/mcp/<ws>/...` e `/hook`/`/statusline` autenticam como o dono do token.

    A ponte MCP só aceita o token do orquestrador do workspace; os testes que não sobem o CLI real
    pedem ao Manager um token novo do orquestrador (revoga o anterior) a cada requisição.
    """
    async def hook(request):
        parts = request.url.path.strip("/").split("/")
        if parts[0] == "mcp" and len(parts) > 1 and parts[1] in manager.workspaces:
            orch = manager.workspaces[parts[1]].orchestrator_id
            request.headers["Authorization"] = f"Bearer {manager.issue_agent_token(orch)}"
    return hook
