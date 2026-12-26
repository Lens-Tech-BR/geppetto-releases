"""
Registry plugável de telemetria (usage por conversa + cota) por CLI.

Como adicionar uma IA nova:
1. Crie `geppetto_app/<cli>.py` com, no mínimo, `QUOTA_SOURCE` e `read_quota(command, env)`; para rastrear
   conversas, também `find_conversation(cwd, since, hint, exclude)` e `read_usage(session_id, cwd, screen_lines)`.
2. Registre um `TelemetryProvider` em `_REGISTRY`, com a chave de `catalog.cli_key(...)` da IA.

O provedor guarda o MÓDULO, não as funções: cada chamada resolve o atributo na hora, então
`monkeypatch.setattr(agy, "read_quota", ...)` continua valendo. Claude (statusLine) não entra aqui:
`get_quota_provider` devolve None e `Manager.refresh_quota` levanta KeyError (HTTP 404).
"""

from dataclasses import dataclass
from types import ModuleType
from typing import Any

from . import agy, catalog, codex, cursor


@dataclass(frozen=True)
class TelemetryProvider:
    kind: str  # chave de catalog.cli_key: "agy", "cursor", "codex"
    module: ModuleType
    supports_session_tracking: bool = True
    quota_takes_env: bool = True  # False: read_quota(command) apenas (agy)
    usage_takes_context: bool = True  # False: read_usage(session_id) apenas (agy)

    @property
    def quota_source(self) -> str:
        return str(getattr(self.module, "QUOTA_SOURCE", self.kind))

    def find_conversation(self, cwd: str, since: float, hint: str | None, exclude: set[str]) -> str | None:
        return self.module.find_conversation(cwd, since, hint, exclude)

    def read_usage(self, session_id: str, cwd: str | None = None,
                   screen_lines: list[str] | None = None) -> dict[str, Any] | None:
        if self.usage_takes_context:
            return self.module.read_usage(session_id, cwd=cwd, screen_lines=screen_lines)
        return self.module.read_usage(session_id)

    def read_quota(self, command: str = "", env: dict[str, str] | None = None) -> dict[str, Any]:
        if self.quota_takes_env:
            return self.module.read_quota(command, env=env)
        return self.module.read_quota(command)


_REGISTRY: dict[str, TelemetryProvider] = {
    "agy": TelemetryProvider("agy", agy, quota_takes_env=False, usage_takes_context=False),
    "cursor": TelemetryProvider("cursor", cursor),
    "codex": TelemetryProvider("codex", codex),
}


def get_quota_provider(provider: Any) -> TelemetryProvider | None:
    """Telemetria de uma IA (`Provider` das configurações); None para Claude e CLIs sem suporte."""
    if provider.adapter == "claude":
        return None
    return _REGISTRY.get(catalog.cli_key(provider.command, provider.adapter, provider.id))


def tracker_for(provider: Any) -> str:
    """Valor de `Agent.tracker`: o `kind` se a IA rastreia conversas pelos arquivos locais; senão vazio."""
    found = get_quota_provider(provider)
    return found.kind if found and found.supports_session_tracking else ""


def get_tracker(kind: str) -> TelemetryProvider | None:
    found = _REGISTRY.get(kind)
    return found if found and found.supports_session_tracking else None
