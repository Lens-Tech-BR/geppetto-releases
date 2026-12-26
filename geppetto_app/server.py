"""
Backend local do app (FastAPI), ouvindo só em 127.0.0.1 numa porta efêmera, com token por execução.

Não é uma interface web: é o canal interno entre a janela nativa, os CLIs (hooks http + statusLine)
e o servidor MCP do orquestrador. Todos os terminais trafegam por um único WebSocket multiplexado.

Tokens (Bearer ou `X-Geppetto-Token`; `?token=` só no `/ws`):

- token da UI (`ui_token`, vai só na URL da janela pywebview): todas as rotas `/api/*` (inclusive
  `/api/license`) e o `/ws`. Nenhum CLI de agente o recebe.
- token POR AGENTE (gerado pelo Manager a cada abertura, só em memória, vai no env `GEPPETTO_TOKEN`, nos
  hooks http e no MCP daquele CLI): `/hook/{agent}/{event}` e `/statusline/{agent}` só para o próprio
  agente; `/mcp/{workspace}/*` só se o dono é o orquestrador daquele workspace. Revogado ao encerrar.

Assim um executor comprometido não lê o e-mail da licença, não troca/apaga a licença, não muda
configurações nem lê a saída de outros terminais pelo `/ws`.
"""

import asyncio
import functools
import hmac
import json
import logging
import math
import secrets
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import bugreport, catalog, features, licensing, self_update
from . import settings as settings_mod
from . import update as update_mod
from .manager import Manager
from .paths import ui_dist_dir
from .prompts import effective_language

logger = logging.getLogger(__name__)

WAIT_MAX_SECONDS = 1800
SPAWN_MAX_AGENTS = 32
PROMPT_MAX_CHARS = 200_000


def _token_from(request_headers: Any, query: Any = None) -> str:
    """Token da requisição: cabeçalho (`Authorization: Bearer` ou `X-Geppetto-Token`).

    `query` só é passado pelo `/ws` (o WebSocket do navegador não manda cabeçalho); rotas HTTP
    nunca aceitam `?token=` (URLs vazam em logs e históricos).
    """
    auth = request_headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request_headers.get("x-geppetto-token") or (query.get("token") if query is not None else "") or ""


def _spawn_errors(items: list[Any], lang: str = "pt-BR") -> list[str]:
    """Justificativa obrigatória: cada agente do lote precisa de task_type válido e reason."""
    en = lang == "en"
    errors = []
    for n, item in enumerate(items, 1):
        who = f"agent {n}" if en else f"agente {n}"
        if not isinstance(item, dict):
            errors.append(f"{who}: invalid item" if en else f"{who}: item inválido")
            continue
        task_type = str(item.get("task_type") or "")
        if task_type not in catalog.TASK_TYPES:
            if en:
                shown = f"'{task_type}' is invalid" if task_type else "is missing"
                errors.append(f"{who}: task_type {shown}; use one of: {', '.join(catalog.TASK_TYPES)}")
            else:
                shown = f"'{task_type}' inválido" if task_type else "ausente"
                errors.append(f"{who}: task_type {shown}; use um de: {', '.join(catalog.TASK_TYPES)}")
        if not str(item.get("reason") or "").strip():
            errors.append(f"{who}: reason is required (why this agent for this task)" if en
                          else f"{who}: reason é obrigatório (por que este agente para esta tarefa)")
        if item.get("complexity") is not None and not catalog.valid_complexity(item["complexity"]):
            keys = ", ".join(catalog.COMPLEXITY_CRITERIA)
            errors.append(f"{who}: complexity is invalid; send exactly these integers from 0 to 2: {keys}" if en
                          else f"{who}: complexity inválida; envie exatamente estes inteiros de 0 a 2: {keys}")
        difficulty = str(item.get("difficulty") or "")
        if difficulty and difficulty not in catalog.DIFFICULTIES:
            errors.append(f"{who}: difficulty '{difficulty}' is invalid; use {', '.join(catalog.DIFFICULTIES)}" if en
                          else f"{who}: difficulty '{difficulty}' inválida; use {', '.join(catalog.DIFFICULTIES)}")
    return errors


LICENSE_REQUIRED = "Licença ativa necessária."
LICENSE_REQUIRED_EN = "Active license required."



def _draft_provider(raw: Any) -> settings_mod.Provider | None:
    """IA do rascunho da UI; None se estiver incompleta (sem id/comando) ou com adaptador inválido."""
    if not isinstance(raw, dict):
        return None
    pid, command = str(raw.get("id") or "").strip(), str(raw.get("command") or "").strip()
    adapter = str(raw.get("adapter") or "generic")
    if not pid or not command or adapter not in settings_mod.ADAPTERS:
        return None
    models = raw.get("models")
    return settings_mod.Provider(
        id=pid, name=str(raw.get("name") or pid), command=command, adapter=adapter,
        models=[str(m).strip() for m in models if str(m).strip()] if isinstance(models, list) else [],
        enabled=bool(raw.get("enabled", True)),
    )


def _draft_profile(raw: Any) -> settings_mod.Profile | None:
    """Executor do rascunho; None sem IA. IA ausente/desativada é descartada depois, no Manager."""
    if not isinstance(raw, dict) or not str(raw.get("provider") or "").strip():
        return None
    provider = str(raw["provider"]).strip()
    model = str(raw.get("model") or "default").strip() or "default"
    effort = str(raw.get("effort") or "").strip().lower()
    avoid_for = settings_mod._task_types(raw.get("avoid_for"))
    strengths = settings_mod._task_types(raw.get("strengths"))
    if strengths is not None and avoid_for:  # o mesmo tipo nas duas listas: evitar vence (como em parse_settings)
        strengths = [t for t in strengths if t not in avoid_for]
    return settings_mod.Profile(
        id=settings_mod.profile_id_for(provider, model, effort), provider=provider, model=model, effort=effort,
        label=str(raw.get("label") or "").strip(), description=str(raw.get("description") or ""),
        strengths=strengths, avoid_for=avoid_for, cost_tier=settings_mod._cost_tier(raw.get("cost_tier")),
    )


def create_app(manager: Manager, restore: bool = True, dev_origin: str | None = None,
               license_manager: licensing.LicenseManager | None = None, ui_token: str | None = None,
               trusted_hosts: set[str] | None = None) -> FastAPI:
    """`ui_token`: token da interface; o app desktop sempre passa um diferente de `manager.token`.

    Sem ele (testes, ferramentas legadas), a UI usa o mesmo token dos agentes.
    Com `features.REMOTE_API_ENABLED` False, `license_manager` é ignorado: o app nasce licenciado (`OpenLicense`)
    e nada de licença, updates pela API ou relatórios vai à rede.
    """
    remote_api = features.REMOTE_API_ENABLED
    lic = (license_manager or licensing.LicenseManager()) if remote_api else licensing.OpenLicense()
    manager.license_manager = lic
    if not remote_api:
        manager.set_license_state(lic.status())  # constante e sem E/S: snapshot e rotas já valem antes do lifespan
    if manager.updater is None:
        manager.updater = self_update.SelfUpdater(manager)
    updater = manager.updater
    reports = bugreport.BugReportService(manager, lic)
    ui_secret = ui_token or manager.token
    recheck_tasks: set[asyncio.Task] = set()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        from .update import check_for_updates
        # a licença é conferida ANTES de restaurar: sem ela nenhum CLI (nem Remote Control) sobe.
        # Ao abrir o app sempre consulta o status online (offline cai no token local até `exp`).
        if remote_api:
            try:
                await lic.refresh(force=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # nunca derruba o boot
                logger.warning("revalidação da licença no boot falhou: %s", type(exc).__name__)
            await apply_license(await asyncio.to_thread(lic.status), activate=False)
        await asyncio.to_thread(self_update.consume_last_result, manager)  # resultado do update anterior
        await manager.start(restore=restore)
        background = [asyncio.create_task(check_for_updates(manager))]
        if remote_api:
            background += [
                # o machine id pode chamar o ioreg/registro: aquece numa thread, nunca no event loop
                asyncio.create_task(asyncio.to_thread(lic.warm)),
                asyncio.create_task(lic.revalidate_forever(on_license_change)),
                asyncio.create_task(reports.resend_forever()),
            ]
        try:
            yield
        finally:
            for task in background:
                task.cancel()
            await asyncio.gather(*background, return_exceptions=True)
            await manager.shutdown()

    async def apply_license(status: dict, activate: bool = True) -> None:
        """Atualiza o estado no manager; ativar sobe os orquestradores abertos, perder encerra os CLIs."""
        was_valid = manager.license_valid
        became_valid = manager.set_license_state(status)
        if was_valid and not manager.license_valid:
            await manager.suspend_for_license()
        elif became_valid and activate:
            await manager.ensure_open_orchestrators()

    def on_license_change(event: dict) -> None:
        manager.broadcast(event)
        asyncio.get_running_loop().create_task(apply_license_event(event))

    async def apply_license_event(_event: dict) -> None:
        await apply_license(await asyncio.to_thread(lic.status))

    async def licensed() -> None:
        """Dependência das rotas que abrem ou controlam sessões e CLIs."""
        if not manager.license_checked:  # lifespan não rodou (ex.: transporte ASGI de teste)
            await apply_license(await asyncio.to_thread(lic.status), activate=False)
        if not manager.is_licensed():
            raise HTTPException(status_code=403, detail=LICENSE_REQUIRED_EN if manager._lang() == "en" else LICENSE_REQUIRED)

    app = FastAPI(title="Geppetto Desktop", lifespan=lifespan, docs_url=None, redoc_url=None)
    if dev_origin:  # só com --ui-url (Vite em desenvolvimento)
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(CORSMiddleware, allow_origins=[dev_origin.rstrip("/")],
                           allow_methods=["*"], allow_headers=["*"])

    allowed_hosts = {
        h.strip().strip("[]").lower()
        for h in (trusted_hosts if trusted_hosts is not None else {"127.0.0.1", "localhost", "::1"})
        if h and h.strip()
    }
    csp_policy = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; "
        "font-src 'self' data:; "
        "connect-src 'self' ws://127.0.0.1:* ws://localhost:*; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "frame-ancestors 'none'; "
        "form-action 'none'"
    )

    def _valid_host(host_header: str) -> bool:
        if not host_header or any(c in host_header for c in "@/\\?# \t\r\n"):
            return False
        try:
            parsed = urlsplit(f"//{host_header}")
            _ = parsed.port
        except ValueError:
            return False
        hostname = (parsed.hostname or "").lower()
        return bool(hostname) and hostname in allowed_hosts

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        if not _valid_host(request.headers.get("host", "")):
            response = JSONResponse({"detail": "invalid host"}, status_code=421)
        else:
            response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if not dev_origin:
            response.headers["Content-Security-Policy"] = csp_policy
        return response

    def _matches(supplied: str, secret: str) -> bool:
        return bool(secret) and hmac.compare_digest(supplied.encode("utf-8"), secret.encode("utf-8"))

    def auth(request: Request) -> None:
        """Token dos agentes: resolve o dono do token (`request.state.agent`); desconhecido/encerrado = 401."""
        agent = manager.agent_for_token(_token_from(request.headers))
        if agent is None:
            raise HTTPException(status_code=401, detail="invalid token" if manager._lang() == "en" else "token inválido")
        request.state.agent = agent

    def _forbidden(en: str, pt: str) -> HTTPException:
        return HTTPException(status_code=403, detail=en if manager._lang() == "en" else pt)

    def own_agent_only(agent_id: str, request: Request) -> None:
        """Hooks e statusLine: só o próprio agente fala em seu nome."""
        if request.state.agent.id != agent_id:
            raise _forbidden("This token belongs to another agent.", "Este token pertence a outro agente.")

    def ui_auth(request: Request) -> None:
        """Token da interface: `/api/*` (o `/ws` confere o mesmo token à parte)."""
        if not _matches(_token_from(request.headers), ui_secret):
            raise HTTPException(status_code=401, detail="invalid token" if manager._lang() == "en" else "token inválido")

    def guard(fn):
        """Erros de domínio viram 400/404 com a mensagem legível para a interface e para o MCP."""
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc).strip("'\"")) from exc
            except (ValueError, FileNotFoundError, RuntimeError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return wrapper

    def orchestrator_only(workspace_id: str, request: Request) -> None:
        """Só o orquestrador do workspace usa a ponte MCP (a entrada global do agy chega a todo agy)."""
        agent = request.state.agent  # dono do token (o cabeçalho X-Geppetto-Agent não conta: é forjável)
        if agent.role != "orchestrator" or agent.workspace_id != workspace_id:
            raise _forbidden("Only this session's orchestrator can open and control subagents.",
                             "Só o orquestrador desta sessão pode abrir e controlar subagentes.")

    protected = [Depends(ui_auth)]  # rotas /api/* (só a interface)
    licensed_protected = [Depends(ui_auth), Depends(licensed)]  # idem, só com licença ativa
    agent_protected = [Depends(auth), Depends(own_agent_only)]  # hooks e statusLine dos CLIs
    mcp_protected = [Depends(auth), Depends(orchestrator_only)]
    mcp_licensed = [*mcp_protected, Depends(licensed)]

    # ------------------------------------------------------------------ relatório para os devs
    @app.post("/api/bugreport/capture", dependencies=protected)
    async def bugreport_capture(body: dict) -> dict:
        return await reports.capture(str(body.get("kind") or "manual"), body.get("error"))

    @app.get("/api/bugreport/{report_id}/screenshot", dependencies=protected)
    async def bugreport_screenshot(report_id: str) -> Response:
        png = reports.screenshot(report_id)
        if png is None:
            raise HTTPException(status_code=404, detail="no screenshot")
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/api/bugreport/{report_id}/send", dependencies=protected)
    @guard
    async def bugreport_send(report_id: str, body: dict) -> dict:
        """403 com `{"detail": {"code": "reports_disabled", "message"}}` se a API remota estiver desligada."""
        try:
            return await reports.send(
                report_id, str(body.get("description") or ""),
                include_log=body.get("include_log", True) is not False,
                include_screenshot=body.get("include_screenshot", True) is not False,
            )
        except bugreport.ReportsDisabled as exc:
            raise HTTPException(status_code=403, detail=exc.to_dict(manager._lang())) from exc

    @app.post("/api/bugreport/{report_id}/attachments", dependencies=protected)
    async def bugreport_attach(report_id: str, request: Request) -> dict:
        """Corpo binário cru (`Content-Type: image/png|image/jpeg`, ≤ 5 MB): sem multipart/dependência nova."""
        if not reports.has(report_id):
            raise HTTPException(status_code=404, detail="report not found")
        limit = bugreport.ATTACHMENT_MAX_BYTES
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > limit:
            raise HTTPException(status_code=413, detail="too_large")
        buf = bytearray()
        async for chunk in request.stream():
            buf += chunk
            if len(buf) > limit:
                raise HTTPException(status_code=413, detail="too_large")
        try:
            return reports.add_attachment(report_id, request.headers.get("content-type", ""), bytes(buf))
        except bugreport.AttachmentError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.reason) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="report not found") from exc

    @app.delete("/api/bugreport/{report_id}/attachments/{attachment_id}", dependencies=protected)
    async def bugreport_detach(report_id: str, attachment_id: str) -> dict:
        try:
            removed = reports.remove_attachment(report_id, attachment_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="report not found") from exc
        if not removed:
            raise HTTPException(status_code=404, detail="attachment not found")
        return {"ok": True}

    @app.delete("/api/bugreport/{report_id}", dependencies=protected)
    async def bugreport_discard(report_id: str) -> dict:
        reports.discard(report_id)
        return {"ok": True}

    # ------------------------------------------------------------------ diálogos nativos (sem a ponte JS do pywebview)
    # O seletor roda em background e o resultado volta pelo WS (`pick_folder_result`): um fetch parado cai em ~60 s no WKWebView.
    native_pick = {"busy": False}
    native_pick_tasks: set[asyncio.Task] = set()

    async def _run_pick_folder(pick_id: str, picker) -> None:
        event: dict[str, Any] = {"type": "pick_folder_result", "id": pick_id, "path": None, "error": None}
        try:
            result = await asyncio.to_thread(picker)
            event["path"] = result.get("path")
            event["error"] = result.get("error")
        except Exception as exc:  # noqa: BLE001 - qualquer falha do seletor vira erro visível na UI
            event["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            native_pick["busy"] = False
        manager.broadcast(event)

    @app.post("/api/native/pick-folder", dependencies=protected)
    async def native_pick_folder() -> dict:
        picker = manager.pick_folder
        if picker is None:
            return {"id": None, "error": "unavailable"}
        if native_pick["busy"]:
            return {"id": None, "error": "busy"}
        native_pick["busy"] = True
        pick_id = secrets.token_urlsafe(8)
        task = asyncio.create_task(_run_pick_folder(pick_id, picker))
        native_pick_tasks.add(task)
        task.add_done_callback(native_pick_tasks.discard)
        return {"id": pick_id, "error": None}

    @app.post("/api/native/open-url", dependencies=protected)
    async def native_open_url(body: dict) -> dict:
        opener = manager.open_url
        url = body.get("url") if isinstance(body, dict) else None
        if opener is None or not isinstance(url, str):
            return {"ok": False}
        return {"ok": bool(await asyncio.to_thread(opener, url))}

    # ------------------------------------------------------------------ estado e configuração
    @app.get("/api/state", dependencies=protected)
    async def state() -> dict:
        return manager.snapshot()

    @app.get("/api/settings", dependencies=protected)
    async def get_settings() -> dict:
        return manager.settings.to_dict()

    @app.get("/api/localized", dependencies=protected)
    async def localized(language: str | None = None) -> dict:
        """task_types e cli_efforts no idioma pedido (prévia ainda não salva das Configurações / tutorial)."""
        return manager.localized_payload(language)

    @app.get("/api/prompts/preview", dependencies=protected)
    async def prompts_preview(language: str | None = None) -> dict:
        """Núcleo travado dos prompts (sem extras do usuário nem dicas) no idioma pedido ou no das configurações."""
        return manager.prompts_preview(language)

    # Export dos agentes para o Orca: só o token da UI (sem `licensed`), para funcionar também na tela de licença
    # bloqueada (é o caminho de migração quando a licença acaba).
    @app.post("/api/agents/export", dependencies=protected)
    async def export_agents() -> dict:
        try:
            return await asyncio.to_thread(manager.export_agents)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}") from exc

    @app.post("/api/agents/export/reveal", dependencies=protected)
    async def reveal_agents_export() -> dict:
        return {"ok": bool(await asyncio.to_thread(manager.reveal_agents_export))}

    def _recheck_updates() -> None:
        manager.latest_update = None
        manager.broadcast({"type": "update_available", "version": None})
        task = asyncio.create_task(update_mod.check_for_updates(manager, once=True))
        recheck_tasks.add(task)
        task.add_done_callback(recheck_tasks.discard)

    @app.put("/api/settings", dependencies=protected)
    @guard
    async def put_settings(body: dict) -> dict:
        previous_lang = manager._lang()
        previous_channel = update_mod.current_channel(manager)
        saved, renames = manager.store.save_with_renames(body)  # app.json primeiro (com os aliases)…
        manager.migrate_profile_ids(renames)  # …depois as referências vivas e o workspaces.json
        manager.broadcast({"type": "settings", "settings": saved.to_dict()})
        manager.reemit_if_language_changed(previous_lang)  # idioma novo: snapshot com task_types/cli_efforts traduzidos
        manager.close_completed_executors()
        if update_mod.current_channel(manager) != previous_channel:
            _recheck_updates()  # canal novo: aviso antigo sai e a checagem roda já
        asyncio.create_task(manager.scan())  # IAs novas ganham versão e modelos detectados
        return saved.to_dict()

    # ------------------------------------------------------------------ update in-app
    # Só o token da UI (sem `licensed`): o update obrigatório precisa funcionar mesmo com a licença bloqueada.
    @app.get("/api/update", dependencies=protected)
    async def get_update() -> dict:
        return {"available": manager.latest_update, "install": updater.state_dict()}

    def _conflict(exc: self_update.UpdateConflict) -> HTTPException:
        return HTTPException(status_code=409, detail=str(exc))

    @app.post("/api/update/download", dependencies=protected, status_code=202)
    async def post_update_download() -> dict:
        try:
            return await updater.start_download()
        except self_update.UpdateConflict as exc:
            raise _conflict(exc) from exc

    @app.post("/api/update/cancel", dependencies=protected)
    async def post_update_cancel() -> dict:
        try:
            return await updater.cancel()
        except self_update.UpdateConflict as exc:
            raise _conflict(exc) from exc

    @app.post("/api/update/install", dependencies=protected, status_code=202)
    async def post_update_install(body: dict) -> dict:
        try:
            return await updater.install(body.get("confirm"))
        except self_update.UpdateConflict as exc:
            raise _conflict(exc) from exc

    # ------------------------------------------------------------------ licença (API LOCAL)
    # Contrato do JSON em `licensing.LicenseManager.status`. A regra "só GET" vale para a API remota;
    # estas rotas são locais e continuam abertas sem licença. Sessões, agentes e ponte MCP exigem licença ativa.
    # `required`: False = base aberta (API remota desligada); a interface esconde tudo que é de licença.
    def _license_json(status: dict) -> dict:
        return {**licensing.localize_status(status, manager._lang()), "required": remote_api}

    @app.get("/api/license", dependencies=protected)
    async def get_license() -> dict:
        return _license_json(await asyncio.to_thread(lic.status))  # o machine id pode chamar o ioreg na 1ª vez

    @app.put("/api/license", dependencies=protected)
    async def put_license(body: dict) -> dict:
        """Body `{token}`: valida e salva. 400 com `{"detail": {"code", "message"}}` se inválido."""
        try:
            saved = await asyncio.to_thread(lic.install, body.get("token"))
        except licensing.LicenseError as exc:
            raise HTTPException(status_code=400, detail=licensing.localize_error(exc.to_dict(), manager._lang())) from exc
        try:  # a licença só vale com um contato online recente: busca já o envelope GEPR1 desta ativação
            await lic.refresh(force=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - offline/erro: o polling tenta de novo
            logger.warning("revalidação após ativação falhou: %s", type(exc).__name__)
        saved = await asyncio.to_thread(lic.status)
        manager.broadcast(lic.public_event(saved))  # sem e-mail: a UI busca o resto via GET
        await apply_license(saved)
        return _license_json(saved)

    @app.delete("/api/license", dependencies=protected)
    async def delete_license() -> dict:
        removed = await asyncio.to_thread(lic.remove)
        manager.broadcast(lic.public_event(removed))
        await apply_license(removed)
        return _license_json(removed)

    @app.post("/api/license/refresh", dependencies=protected)
    async def refresh_license_route() -> dict:
        changed = await lic.refresh(force=True)
        current = await asyncio.to_thread(lic.status)
        if changed:
            manager.broadcast(lic.public_event(current))
        await apply_license(current)
        return _license_json(current)

    @app.post("/api/detect", dependencies=protected)
    @guard
    async def detect(body: dict) -> dict:
        """Versão e modelos de uma IA ainda não salva (botão Verificar)."""
        models_cmd = [str(a) for a in body.get("models_cmd") or [] if str(a).strip()]
        return await settings_mod.detect(str(body.get("command") or ""), models_cmd)

    @app.post("/api/scan", dependencies=protected)
    async def scan() -> dict:
        return await manager.scan()

    @app.post("/api/providers/{provider_id}/quota", dependencies=protected)
    @guard
    async def provider_quota(provider_id: str) -> dict:
        """Relê agora a cota de uma IA com leitor em telemetry.py (agy, cursor, codex); 404 se a IA não existir ou não tiver (ex.: Claude, que usa o statusLine)."""
        return await manager.refresh_quota(provider_id, force=True)

    @app.get("/api/executors/suggestions", dependencies=protected)
    @guard
    async def executor_suggestions(language: str | None = None) -> dict:
        """Pacotes de executores por custo-benefício e avaliação do setup atual (aba de executores)."""
        return manager.executor_suggestions(language=language)

    @app.post("/api/executors/suggestions", dependencies=protected)
    @guard
    async def executor_suggestions_draft(body: dict) -> dict:
        """Mesmas sugestões, calculadas sobre o rascunho de Configurações (IAs ativadas e executores ainda não salvos)."""
        body = body if isinstance(body, dict) else {}
        providers = None
        if isinstance(body.get("providers"), list):
            providers = [p for raw in body["providers"] if (p := _draft_provider(raw))]
        executors = None
        if isinstance(body.get("executors"), list):
            executors = [x for raw in body["executors"] if (x := _draft_profile(raw))]
        return manager.executor_suggestions(providers, executors, body.get("language"))

    @app.post("/api/catalog/resolve", dependencies=protected)
    @guard
    async def catalog_resolve(body: dict) -> dict:
        """Ficha do catálogo de uma IA + modelo, inclusive de IA ainda não salva (tela de papéis)."""
        provider = body.get("provider") if isinstance(body.get("provider"), dict) else {}
        return catalog.describe(
            str(provider.get("command") or ""), str(provider.get("adapter") or "generic"),
            str(provider.get("id") or ""), str(body.get("model") or "default"),
            effective_language(body["language"]) if body.get("language") else manager._lang(),
        )

    # ------------------------------------------------------------------ sessões (workspaces)
    @app.post("/api/workspaces", dependencies=licensed_protected)
    @guard
    async def create_workspace(body: dict) -> dict:
        ws = await manager.create_workspace(
            str(body.get("name") or ""), str(body.get("cwd") or ""), body.get("orchestrator") or None,
            slug=str(body.get("slug") or ""),
        )
        return ws.public()

    @app.post("/api/workspaces/{workspace_id}/close", dependencies=protected)
    @guard
    async def close_workspace(workspace_id: str) -> dict:
        await manager.close_workspace(workspace_id)
        return {"ok": True}

    @app.post("/api/workspaces/{workspace_id}/resume", dependencies=licensed_protected)
    @guard
    async def resume_workspace(workspace_id: str) -> dict:
        return (await manager.resume_workspace(workspace_id)).public()

    @app.delete("/api/workspaces/{workspace_id}", dependencies=protected)
    @guard
    async def forget_workspace(workspace_id: str) -> dict:
        await manager.forget_workspace(workspace_id)
        return {"ok": True}

    @app.post("/api/workspaces/{workspace_id}/orchestrator", dependencies=licensed_protected)
    @guard
    async def restart_orchestrator(workspace_id: str, body: dict) -> dict:
        ws = manager._workspace(workspace_id)
        new_profile = str(body.get("orchestrator") or "")
        if new_profile:  # troca explícita: aqui sim vale o que está nas configurações
            found = manager.settings.orchestrator(new_profile)  # aceita um id antigo (aliases)
            if not found:
                raise ValueError(f"Orquestrador '{new_profile}' não existe nas configurações.")
            provider = manager._provider(manager.settings, found.provider)
            if found.id != ws.orchestrator_profile:  # troca de modelo: orquestrador novo, marcado na sessão
                if ws.orchestrator_id and ws.orchestrator_id in manager.agents:
                    await manager.kill(ws.orchestrator_id)
                    manager.agents.pop(ws.orchestrator_id, None)
                    manager.broadcast({"type": "agent_removed", "id": ws.orchestrator_id})
                    ws.orchestrator_id = ws.orchestrator_session_id = None
                manager._stamp_orchestrator(ws, found, provider)
        agent = await manager.start_orchestrator(workspace_id, resume=bool(body.get("resume")))
        manager._save_state()
        return agent.public()

    @app.post("/api/workspaces/{workspace_id}/sessions", dependencies=licensed_protected)
    @guard
    async def open_session(workspace_id: str, body: dict) -> dict:
        agent = await manager.open_session(
            workspace_id, str(body.get("provider") or ""), str(body.get("model") or "default"),
            str(body.get("title") or ""),
        )
        return agent.public()

    @app.post("/api/workspaces/{workspace_id}/demand", dependencies=licensed_protected)
    @guard
    async def demand(workspace_id: str, body: dict) -> dict:
        ws = manager._workspace(workspace_id)
        if not ws.orchestrator_id:
            raise ValueError("This workspace has no active orchestrator." if manager._lang() == "en"
                             else "Este workspace está sem orquestrador ativo.")
        await manager.send(ws.orchestrator_id, str(body.get("text") or ""))
        return {"ok": True}

    @app.post("/api/agents/{agent_id}/kill", dependencies=protected)
    @guard
    async def kill_agent(agent_id: str) -> dict:
        await manager.kill(agent_id)
        return {"ok": True}

    @app.delete("/api/agents/{agent_id}", dependencies=protected)
    @guard
    async def remove_agent(agent_id: str) -> dict:
        await manager.remove(agent_id)
        return {"ok": True}

    @app.post("/api/agents/{agent_id}/reopen", dependencies=licensed_protected)
    @guard
    async def reopen_agent(agent_id: str) -> dict:
        return (await manager.reopen(agent_id)).public()

    @app.post("/api/agents/{agent_id}/show", dependencies=protected)
    @guard
    async def show_agent(agent_id: str) -> dict:
        return manager.set_hidden(agent_id, False).public()

    @app.post("/api/agents/{agent_id}/remote-control", dependencies=licensed_protected)
    @guard
    async def remote_control(agent_id: str, request: Request) -> dict:
        body = await request.json()
        enabled = body.get("enabled") if isinstance(body, dict) else None
        if not isinstance(enabled, bool):
            raise ValueError("Informe 'enabled' (true ou false).")
        return (await manager.set_remote_control(agent_id, enabled)).public()

    # ------------------------------------------------------------------ hooks do Claude Code
    @app.post("/hook/{agent_id}/{event}", dependencies=agent_protected)
    async def hook(agent_id: str, event: str, request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except (json.JSONDecodeError, ValueError):
            payload = None
        valid = isinstance(payload, dict)
        try:
            # O corpo volta ao Claude Code: lembrete do papel ou recusa de edição (só o orquestrador).
            reply = await manager.on_hook(agent_id, event, payload if valid else {})
        except KeyError:
            reply = {}  # agente removido: o hook não deve travar nem falhar o CLI
        return JSONResponse(reply if valid else {})

    @app.post("/statusline/{agent_id}", dependencies=agent_protected)
    async def statusline(agent_id: str, request: Request) -> dict:
        try:
            payload = await request.json()
        except (json.JSONDecodeError, ValueError):
            payload = {}
        return {"line": manager.on_statusline(agent_id, payload if isinstance(payload, dict) else {})}

    # ------------------------------------------------------------------ ponte do servidor MCP
    @app.get("/mcp/{workspace_id}/executors", dependencies=mcp_protected)
    @guard
    async def mcp_executors(workspace_id: str) -> dict:
        return manager.executors_payload(workspace_id)

    @app.post("/mcp/{workspace_id}/spawn", dependencies=mcp_licensed)
    @guard
    async def mcp_spawn(workspace_id: str, body: dict) -> dict:
        agents = body.get("agents") if isinstance(body.get("agents"), list) else [body]
        lang = manager._lang()
        if len(agents) > SPAWN_MAX_AGENTS:
            raise ValueError(f"Too many agents in one batch (max {SPAWN_MAX_AGENTS})." if lang == "en"
                             else f"Agentes demais num lote (máximo {SPAWN_MAX_AGENTS}).")
        for item in agents:
            if isinstance(item, dict) and len(str(item.get("prompt") or "")) > PROMPT_MAX_CHARS:
                raise ValueError(f"prompt too long (max {PROMPT_MAX_CHARS} characters)." if lang == "en"
                                 else f"prompt longo demais (máximo {PROMPT_MAX_CHARS} caracteres).")
        errors = _spawn_errors(agents, lang)
        if errors:  # o lote inteiro é recusado antes de abrir qualquer agente
            raise ValueError(("spawn_agents refused:\n" if lang == "en" else "spawn_agents recusado:\n") + "\n".join(errors))
        created = []
        # Os ids de depends_on podem referir-se a agentes criados neste mesmo lote pelo "ref".
        refs: dict[str, str] = {}
        for item in agents:
            deps = [refs.get(str(d), str(d)) for d in (item.get("depends_on") or [])]
            difficulty = str(item.get("difficulty") or "")
            if item.get("complexity") is not None:  # a pontuação vence a dificuldade informada
                difficulty = catalog.difficulty_from_complexity(item["complexity"], str(item["task_type"]))
            agent = await manager.spawn(
                workspace_id, str(item.get("executor") or ""), str(item.get("prompt") or ""),
                title=str(item.get("title") or ""), depends_on=deps, isolate=bool(item.get("isolate")),
                task_type=str(item["task_type"]), reason=str(item["reason"]),
                difficulty=difficulty, retry_of=str(item.get("retry_of") or "") or None,
                pump=False,
            )
            if item.get("ref"):
                refs[str(item["ref"])] = agent.id
            created.append(agent)
        await manager._pump()  # lança o lote inteiro em paralelo (respeitando max_parallel)
        briefs = []
        for agent in created:
            brief = agent.brief()
            if warning := manager.retry_warning(agent):
                brief["warning"] = warning
            briefs.append(brief)
        created = briefs
        return {"agents": created}

    @app.post("/mcp/{workspace_id}/wait", dependencies=mcp_protected)
    @guard
    async def mcp_wait(workspace_id: str, body: dict) -> dict:
        ids = [str(i) for i in (body.get("agent_ids") or [])]
        if not ids:
            ids = [a.id for a in manager.agents.values()
                   if a.workspace_id == workspace_id and a.role == "executor"]
        raw = body.get("timeout_seconds")
        if raw is None:
            raw = 600
        bad = ("timeout_seconds must be a finite number greater than 0 and at most %d." % WAIT_MAX_SECONDS
               if manager._lang() == "en" else
               "timeout_seconds precisa ser um número finito maior que 0 e no máximo %d." % WAIT_MAX_SECONDS)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw) or not 0 < raw <= WAIT_MAX_SECONDS:
            raise ValueError(bad)
        timeout = float(raw)
        return await manager.wait(ids, timeout, mode=str(body.get("mode") or "all"))

    @app.get("/mcp/{workspace_id}/agents", dependencies=mcp_protected)
    @guard
    async def mcp_agents(workspace_id: str) -> dict:
        manager._workspace(workspace_id)
        return {"agents": [a.brief() for a in manager.agents.values()
                           if a.workspace_id == workspace_id and a.role == "executor"]}

    @app.post("/mcp/{workspace_id}/send", dependencies=mcp_licensed)
    @guard
    async def mcp_send(workspace_id: str, body: dict) -> dict:
        agent = manager.agent(str(body.get("agent_id")))
        if agent.workspace_id != workspace_id:
            raise KeyError("agent from another workspace" if manager._lang() == "en" else "agente de outro workspace")
        await manager.send(agent.id, str(body.get("message") or ""), correction=agent.role == "executor")
        return agent.brief()

    @app.post("/mcp/{workspace_id}/kill", dependencies=mcp_protected)
    @guard
    async def mcp_kill(workspace_id: str, body: dict) -> dict:
        agent = manager.agent(str(body.get("agent_id")))
        if agent.workspace_id != workspace_id:
            raise KeyError("agent from another workspace" if manager._lang() == "en" else "agente de outro workspace")
        await manager.kill(agent.id)
        return agent.brief()

    def _valid_ws_origin(websocket: WebSocket) -> bool:
        origin = websocket.headers.get("origin")
        if not origin:
            return True
        if dev_origin and origin.rstrip("/") == dev_origin.rstrip("/"):
            return True
        try:
            parsed = urlsplit(origin)
            origin_port = parsed.port
        except ValueError:
            return False
        if parsed.scheme.lower() != "http" or parsed.username or parsed.password:
            return False
        if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            return False
        if (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost"):
            return False
        server_port = websocket.url.port
        if server_port is None:
            try:
                server_port = urlsplit(f"//{websocket.headers.get('host', '')}").port
            except ValueError:
                server_port = None
        return origin_port == server_port

    # ------------------------------------------------------------------ WebSocket (terminais + eventos)
    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket) -> None:
        if not _valid_ws_origin(websocket):
            await websocket.close(code=4403)
            return
        if not _matches(_token_from(websocket.headers, websocket.query_params), ui_secret):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        queue = manager.subscribe()
        await websocket.send_json(manager.snapshot())
        while manager.pending_notices:  # avisos de boot (ex.: resultado do update anterior)
            await websocket.send_json(manager.pending_notices.pop(0))

        async def sender() -> None:
            while True:
                message = await queue.get()
                if message.get("type") == "__overflow__":
                    await websocket.close(code=4000)
                    return
                await websocket.send_json(message)

        async def receiver() -> None:
            while True:
                msg = await websocket.receive_json()
                kind = msg.get("type")
                if kind == "input":
                    if not manager.is_licensed():
                        continue
                    manager.write_input(str(msg.get("id")), str(msg.get("data") or ""))
                elif kind == "resize":
                    manager.resize(str(msg.get("id")), int(msg.get("rows") or 0), int(msg.get("cols") or 0))
                elif kind == "attach":
                    agent_id = str(msg.get("id"))
                    data, seq = manager.replay(agent_id)
                    await websocket.send_json({"type": "replay", "id": agent_id, "data": data, "seq": seq})
                elif kind == "focus":
                    manager.set_ui_focus(bool(msg.get("focused")), msg.get("workspace_id"))

        tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        except WebSocketDisconnect:
            pass
        finally:
            for task in tasks:
                task.cancel()
            manager.unsubscribe(queue)

    # ------------------------------------------------------------------ interface (build estático)
    dist = ui_dist_dir()
    if (dist / "index.html").exists():
        if (dist / "assets").exists():
            app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/")
        async def index() -> FileResponse:
            return FileResponse(dist / "index.html")

        @app.get("/{name}")
        async def root_file(name: str):
            target = (dist / name).resolve()
            if target.parent == dist.resolve() and target.is_file():
                return FileResponse(target)
            raise HTTPException(status_code=404)
    else:
        @app.get("/")
        async def missing_ui() -> HTMLResponse:
            if manager._lang() == "en":
                return HTMLResponse(
                    "<h3 style='font-family:sans-serif'>Interface not built.</h3>"
                    "<p style='font-family:sans-serif'>Run <code>npm run build</code> in <code>ui/</code>.</p>"
                )
            return HTMLResponse(
                "<h3 style='font-family:sans-serif'>Interface não compilada.</h3>"
                "<p style='font-family:sans-serif'>Rode <code>npm run build</code> em <code>ui/</code>.</p>"
            )

    return app
