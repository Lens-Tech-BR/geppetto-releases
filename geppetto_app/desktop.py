"""
Ponto de entrada do aplicativo: sobe o backend local numa thread e abre a janela nativa
(pywebview → WebView2 no Windows, WKWebView no macOS). Fechar a janela encerra todos os CLIs abertos.
"""

import argparse
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, NoReturn

import uvicorn

from . import __version__, winjob
from .manager import Manager
from .paths import home_dir
from .secure_fs import chmod_private, ensure_private_dir
from .server import create_app
from .settings import SettingsStore
from .terminal import fresh_path
from .winconsole import hide_console


def _is_app_foreground() -> bool:
    """O app é o primeiro plano do SO? Cmd+Tab/Alt+Tab nem sempre dispara `window.blur` no WKWebView/WebView2.
    Tolerante a falhas: sem resposta confiável, assume primeiro plano (comportamento anterior)."""
    try:
        if sys.platform == "darwin":
            from AppKit import NSApplication

            app = NSApplication.sharedApplication()
            return bool(app.isActive()) if app else True
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return False
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            return pid.value == os.getpid()
    except Exception:
        return True
    return True


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Backend:
    def __init__(self, port: int | None = None, dev_origin: str | None = None):
        self.port = port or _free_port()
        # Dois segredos: `token` vai para os CLIs (env, hooks, MCP) e só abre hooks/statusLine/MCP;
        # `ui_token` vai só na URL da janela e abre /api/* e /ws (licença, configurações, terminais).
        self.token = secrets.token_urlsafe(32)
        self.ui_token = secrets.token_urlsafe(32)
        self.url = f"http://127.0.0.1:{self.port}"
        self.manager = Manager(SettingsStore(), base_url=self.url, token=self.token)
        config = uvicorn.Config(
            create_app(self.manager, dev_origin=dev_origin, ui_token=self.ui_token), host="127.0.0.1",
            port=self.port,
            log_level="warning", log_config=None, ws_max_size=16 * 1024 * 1024, lifespan="on",
            loop="asyncio",  # já o efetivo no Windows; no macOS evita o uvloop (mal empacotado pelo PyInstaller)
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, name="geppetto-backend", daemon=True)

    def start(self, timeout: float = 20) -> None:
        self.thread.start()
        deadline = time.time() + timeout
        while not self.server.started:
            if time.time() > deadline or not self.thread.is_alive():
                raise RuntimeError("O backend local não subiu.")
            time.sleep(0.05)

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)

    def request_exit(self, window: Any = None) -> None:
        """Pede o encerramento NORMAL (usado pelo update in-app): fecha a janela (webview.start retorna e
        o `finally` chama `exit()`: persiste as sessões e mata os terminais) ou, sem janela, sai direto."""
        if window is not None:
            try:
                window.destroy()
                return
            except Exception:
                pass
        threading.Thread(target=self.exit, name="geppetto-exit", daemon=True).start()

    def exit(self) -> NoReturn:
        """
        Encerra os CLIs (lifespan → manager.shutdown, com prazo) e sai na hora. O os._exit evita um
        Geppetto.exe fantasma preso em thread não daemon (executor do asyncio num subprocess.run,
        pywebview/pythonnet); com o job do app, qualquer filho que restar morre junto.
        """
        try:
            self.stop()
        finally:
            logging.shutdown()
            os._exit(0)


_ALLOWED_URL_SCHEMES = ("http", "https", "mailto")


def open_external_url(url: object) -> bool:
    """Valida e abre a URL no navegador padrão. Windows: `webbrowser.open` (ShellExecute); macOS/Linux: `open`/`xdg-open`
    via `proc.popen_hidden` (o `webbrowser` bloquearia/falha em apps sem terminal e não passa por proc.py)."""
    from urllib.parse import urlsplit

    from .proc import popen_hidden

    if not isinstance(url, str):
        return False
    url = url.strip()
    if not url or len(url) > 4096 or any(ord(c) < 32 or ord(c) == 127 for c in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme.lower() not in _ALLOWED_URL_SCHEMES:
        return False
    if parts.scheme.lower() != "mailto" and not parts.netloc:
        return False
    try:
        if sys.platform == "win32":
            import webbrowser  # usa os.startfile internamente; sem janela de console

            if not webbrowser.open(url):
                return False
        else:
            popen_hidden(["open" if sys.platform == "darwin" else "xdg-open", url])
        return True
    except Exception:
        logging.getLogger(__name__).debug("open_url falhou: %s", url, exc_info=True)
        return False


log = logging.getLogger(__name__)
PICKER_TIMEOUT = 600  # segundos; o usuário pode demorar escolhendo a pasta


def _log_picker_env() -> None:
    try:
        import platform

        try:
            import webview

            wv = getattr(webview, "__version__", None) or "?"
        except Exception:
            wv = "indisponível"
        log.info("pick_folder: plataforma=%s macOS=%s pywebview=%s", sys.platform, platform.mac_ver()[0] or "-", wv)
    except Exception:
        pass


def _normalize_folder(raw: object) -> str | None:
    text = str(raw or "").strip()
    if not text:
        return None
    return os.path.normpath(os.path.expanduser(text))  # tira a "/" final do osascript


def _activate_app_mac() -> None:
    """Traz o app para a frente (o painel pode abrir atrás da janela no macOS 26). Sempre na thread principal."""
    try:
        from AppKit import NSApplication
        from PyObjCTools import AppHelper

        def _activate() -> None:
            app = NSApplication.sharedApplication()
            try:
                app.activate()  # macOS 14+
            except Exception:
                app.activateIgnoringOtherApps_(True)

        AppHelper.callAfter(_activate)
        time.sleep(0.15)  # deixa a ativação assentar antes do painel
    except Exception:
        log.debug("ativação do app no macOS falhou", exc_info=True)


def _osascript_pick_folder() -> tuple[str | None, str | None]:
    """Fallback do macOS: `choose folder` via osascript. Cancelar (rc 1 / -128) é `(None, None)`."""
    from .proc import run_hidden

    script = 'POSIX path of (choose folder with prompt "Geppetto")'
    proc = run_hidden(["osascript", "-e", script], capture_output=True, text=True, timeout=PICKER_TIMEOUT)
    if proc.returncode == 0:
        return _normalize_folder(proc.stdout), None
    err = (proc.stderr or "").strip()
    if "User canceled" in err or "-128" in err:
        return None, None
    return None, f"osascript rc={proc.returncode}: {err[:200]}"


# macOS: retorno vazio mais rápido que isto (sem painel visível) é falha silenciosa do pywebview.
PICK_FOLDER_FAST_EMPTY_SECONDS = 0.4


def _pick_folder_impl(window) -> tuple[str | None, str | None]:
    mac = sys.platform == "darwin"
    if mac:
        _activate_app_mac()
    try:
        import webview

        dialog = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
        if dialog is None:
            dialog = webview.FOLDER_DIALOG
        if window is None:
            raise RuntimeError("janela indisponível")
        started = time.monotonic()
        result = window.create_file_dialog(dialog)
        elapsed = time.monotonic() - started
    except Exception as exc:
        log.warning("create_file_dialog falhou: %s", exc, exc_info=True)
        if not mac:
            return None, f"{type(exc).__name__}: {exc}"
        return _osascript_pick_folder()
    if not result:
        if mac and elapsed < PICK_FOLDER_FAST_EMPTY_SECONDS:
            log.warning("pick_folder: retorno vazio em %.2f s, usando fallback", elapsed)
            return _osascript_pick_folder()
        return None, None
    return _normalize_folder(result[0] if isinstance(result, (list, tuple)) else result), None


class WindowApi:
    """
    Funções nativas expostas à interface (window.pywebview.api). Atributos públicos daqui são
    expostos ao JS recursivamente pelo pywebview — por isso a janela fica em `_window`.
    """

    def __init__(self) -> None:
        self._window = None

    def pick_folder(self) -> dict[str, str | None]:
        """
        Abre o seletor nativo de pasta. Devolve `{"path": str | None, "error": str | None}`:
        cancelar o painel dá `path=None, error=None`; falha real dá `error` preenchido (a UI então
        deixa o usuário digitar o caminho). No macOS ativa o app antes e, se o pywebview falhar,
        cai no `osascript`. Diagnóstico (versão do macOS/pywebview, exceções, duração) vai para
        `~/.geppetto/app.log`.
        """
        start = time.monotonic()
        _log_picker_env()
        try:
            path, error = _pick_folder_impl(self._window)
        except Exception as exc:  # nunca propaga: a UI precisa distinguir falha de cancelamento
            log.warning("pick_folder falhou: %s", exc, exc_info=True)
            path, error = None, f"{type(exc).__name__}: {exc}"
        log.info("pick_folder concluiu em %.2fs (escolheu=%s, erro=%s)", time.monotonic() - start, bool(path), error)
        return {"path": path, "error": error}

    def open_url(self, url: str) -> bool:
        """Abre `http(s)://` ou `mailto:` no navegador padrão do sistema (nunca `file:`/`javascript:`)."""
        return open_external_url(url)


def _capture_macos(window, max_width: int, timeout: float) -> bytes | None:
    """`WKWebView.takeSnapshot…` na thread principal: só o conteúdo do webview, sem permissão de Gravação de Tela."""
    from AppKit import NSBitmapImageFileTypePNG, NSBitmapImageRep
    from PyObjCTools import AppHelper
    from WebKit import WKSnapshotConfiguration
    from webview.platforms.cocoa import BrowserView

    view = BrowserView.instances[window.uid].webview
    done = threading.Event()
    box: dict[str, object] = {}

    def completion(image, error) -> None:
        box["image"], box["error"] = image, error
        done.set()

    def start() -> None:
        try:
            config = WKSnapshotConfiguration.alloc().init()
            if max_width:
                config.setSnapshotWidth_(max_width)
            view.takeSnapshotWithConfiguration_completionHandler_(config, completion)
        except Exception as exc:  # noqa: BLE001 - erro do ObjC vira "sem imagem"
            box["error"] = exc
            done.set()

    AppHelper.callAfter(start)
    if not done.wait(timeout) or box.get("image") is None:
        return None
    rep = NSBitmapImageRep.alloc().initWithData_(box["image"].TIFFRepresentation())
    png = rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, None)
    return bytes(png) if png is not None else None


def _capture_windows(window, timeout: float) -> bytes | None:
    """`CoreWebView2.CapturePreviewAsync` (PNG) na instância WebView2 do pywebview (só a área do webview)."""
    from System import Action  # type: ignore[import-not-found]
    from System.IO import MemoryStream  # type: ignore[import-not-found]
    from Microsoft.Web.WebView2.Core import CoreWebView2CapturePreviewImageFormat  # type: ignore[import-not-found]
    from webview.platforms import winforms

    control = winforms.BrowserView.instances[window.uid].browser.webview
    stream = MemoryStream()
    box: dict[str, object] = {}

    def start() -> None:
        box["task"] = control.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, stream)

    control.Invoke(Action(start))  # inicia na thread da UI; espera aqui, fora dela
    if not box["task"].Wait(int(timeout * 1000)):
        return None
    return bytes(stream.ToArray())


def make_window_capturer(window, timeout: float = 8.0):
    """Callable `(max_width) -> PNG | None` que captura só a janela do Geppetto (registrado em `manager.capture_window`)."""
    def capture(max_width: int = 0) -> bytes | None:
        try:
            if sys.platform == "darwin":
                return _capture_macos(window, max_width, timeout)
            if sys.platform == "win32":
                return _capture_windows(window, timeout)
        except Exception:
            logging.getLogger("geppetto.desktop").warning("captura da janela falhou", exc_info=True)
        return None  # Linux/sem webview nativo: o relatório segue sem imagem
    return capture


def _wire_focus_events(window, manager: Manager) -> None:
    """Eventos nativos de foco do pywebview (quando existem) mantêm `manager.ui_focused` em dia."""
    events = getattr(window, "events", None)
    for name, focused in (("focused", True), ("blurred", False), ("minimized", False), ("restored", True)):
        event = getattr(events, name, None)
        if event is None:
            continue
        try:
            event += lambda *_a, _v=focused: setattr(manager, "ui_focused", _v)
        except Exception:
            logging.getLogger("geppetto.desktop").debug("evento %s indisponível", name, exc_info=True)


LOG_MAX_BYTES = 2 * 1024 * 1024
LOG_BACKUP_COUNT = 5


class _PrivateRotatingFileHandler(RotatingFileHandler):
    """Garante permissão 0600 no arquivo de log na abertura e após cada rotação."""

    def _open(self):
        stream = super()._open()
        chmod_private(Path(self.baseFilename))
        return stream


def configure_logging(log_path: Path | None = None) -> RotatingFileHandler:
    """Configura log rotativo (2 MB × 5) com permissão 0600 e silencia URLs de httpx/httpcore."""
    path = log_path or (home_dir() / "app.log")
    ensure_private_dir(path.parent)
    handler = _PrivateRotatingFileHandler(
        str(path), maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUP_COUNT, encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    return handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="Geppetto", description="Orquestrador de CLIs de IA")
    parser.add_argument("--port", type=int, default=None, help="porta fixa do backend local")
    parser.add_argument("--ui-url", default=None, help="carrega a interface de outra origem (dev do Vite)")
    parser.add_argument("--headless", action="store_true", help="só o backend, sem janela (depuração)")
    parser.add_argument("--debug", action="store_true", help="DevTools na janela")
    args = parser.parse_args(argv)
    hide_console()  # antes de qualquer ConPTY/subprocess: nenhuma janela de console pisca

    configure_logging()
    winjob.adopt_app()  # os CLIs e seus filhos morrem com o app, mesmo em crash/encerramento forçado
    if sys.platform != "win32":
        # Aberto pelo Finder, o app herda PATH=/usr/bin:/bin:…: os subprocess diretos (`claude
        # --version`, `agy mcp add`, cota) não achariam o node dos shims `#!/usr/bin/env node`.
        os.environ["PATH"] = fresh_path()
    backend = Backend(args.port, dev_origin=args.ui_url)
    backend.start()
    # Para diagnóstico (o .exe não tem console). Sem o token da UI: ~/.geppetto é legível pelos CLIs.
    runtime = home_dir() / "runtime.json"
    runtime.write_text(json.dumps({"url": backend.url, "pid": os.getpid()}), encoding="utf-8")
    page = f"{args.ui_url or backend.url}/?token={backend.ui_token}"
    if args.ui_url:
        page += f"&backend={backend.url}"

    backend.manager.request_exit = backend.request_exit
    if args.headless:
        print(f"Geppetto {__version__} backend em {backend.url}\nInterface: {page}", flush=True)
        try:
            while backend.thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        backend.exit()

    import webview

    api = WindowApi()
    window = webview.create_window(
        f"Geppetto {__version__}", page, js_api=api,
        width=1600, height=960, min_size=(960, 600), background_color="#0d1117",
    )
    api._window = window
    backend.manager.request_exit = lambda: backend.request_exit(window)
    backend.manager.window_active = _is_app_foreground
    backend.manager.capture_window = make_window_capturer(window)
    backend.manager.pick_folder = api.pick_folder
    backend.manager.open_url = open_external_url
    _wire_focus_events(window, backend.manager)
    try:
        webview.start(debug=args.debug, private_mode=False)
    finally:
        backend.exit()
    return 0  # inalcançável (os._exit); mantém a assinatura de main


if __name__ == "__main__":
    sys.exit(main())
