# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: gera dist/Geppetto/ com dois executáveis que compartilham as mesmas bibliotecas:
#   Geppetto.exe          a janela (sem console)
#   geppetto-helper.exe   auxiliar de console chamado pelos CLIs (servidor MCP stdio + statusLine)
# Use `python packaging/build.py` — ele compila a interface antes.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

sys.path.insert(0, str(Path(SPECPATH)))
import metadata  # noqa: E402  (packaging/metadata.py)

ROOT = Path(SPECPATH).parent
UI_DIST = ROOT / "ui" / "dist"
if not (UI_DIST / "index.html").exists():
    raise SystemExit("ui/dist não existe: rode `npm run build` em ui/ (ou use packaging/build.py).")

hidden = (
    collect_submodules("uvicorn")
    + collect_submodules("websockets")
    + collect_submodules("geppetto_app")
    + ["core.worktree", "pyte", "yaml"]
    # licenciamento: Ed25519 da `cryptography` (o hook do pyinstaller-hooks-contrib leva o binding Rust)
    + ["cryptography.hazmat.primitives.asymmetric.ed25519", "cryptography.hazmat.bindings._rust"]
)
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

# winpty (só Windows): o .pyd (coletado pela Analysis) importa winpty.dll e conpty.dll na carga; o OpenConsole.exe
# (Microsoft) é o host do ConPTY. winpty-agent.exe só serve ao backend WinPTY, que o app não usa.
winpty_files = []
if IS_WIN:
    _winpty_dir = Path(__import__("winpty").__file__).parent
    winpty_files = collect_dynamic_libs("winpty") + [(str(_winpty_dir / "OpenConsole.exe"), "winpty")]
ICON = str(ROOT / "packaging" / ("geppetto.icns" if IS_MAC else "geppetto.ico"))

app = Analysis(
    [str(ROOT / "packaging" / "entry_app.py")],
    pathex=[str(ROOT)],
    binaries=winpty_files,
    datas=[(str(UI_DIST), "ui")] + collect_data_files("webview"),
    hiddenimports=hidden + collect_submodules("webview"),
    excludes=["tkinter", "matplotlib", "numpy", "pytest", "PIL"],
)
helper = Analysis(
    [str(ROOT / "packaging" / "entry_helper.py")],
    pathex=[str(ROOT)],
    hiddenimports=["geppetto_app.helper"],
    excludes=["tkinter", "matplotlib", "numpy", "pytest", "PIL", "webview", "uvicorn", "fastapi"],
)



def _sem_winpty_agent(toc):
    """Garante que nenhum winpty-agent.exe entre no pacote, nem via hooks."""
    return [item for item in toc if Path(item[0]).name.lower() != "winpty-agent.exe"
            and Path(item[1]).name.lower() != "winpty-agent.exe"]


for _analysis in (app, helper):
    _analysis.binaries = _sem_winpty_agent(_analysis.binaries)
    _analysis.datas = _sem_winpty_agent(_analysis.datas)

def _exe_extra(filename, description):
    """Windows: recurso de versão (importa PyInstaller.utils.win32). macOS: sem emulação de argv."""
    return {"version": metadata.version_info(filename, description)} if IS_WIN else {"argv_emulation": False}


app_exe = EXE(
    PYZ(app.pure),
    app.scripts,
    [],
    exclude_binaries=True,
    name="Geppetto",
    console=False,
    icon=ICON,
    upx=False,
    **_exe_extra("Geppetto.exe", metadata.APP_DESCRIPTION),
)
helper_exe = EXE(
    PYZ(helper.pure),
    helper.scripts,
    [],
    exclude_binaries=True,
    name="geppetto-helper",
    console=True,
    icon=ICON,
    upx=False,
    **_exe_extra("geppetto-helper.exe", metadata.HELPER_DESCRIPTION),
)
coll = COLLECT(
    app_exe, app.binaries, app.datas,
    helper_exe, helper.binaries, helper.datas,
    name="Geppetto",
    upx=False,
    upx_exclude=[],
)

if IS_MAC:
    # BUNDLE coloca os dois executáveis em Contents/MacOS, binários em Contents/Frameworks (= sys._MEIPASS)
    # e datas em Contents/Resources, com symlinks para Frameworks (sys._MEIPASS/ui continua válido).
    # COLLECT herda `console` do último EXE (o helper, True), o que o BUNDLE traduziria em
    # LSBackgroundOnly: sobrescrito abaixo, senão a janela nunca aparece.
    _version = metadata.version()
    app_bundle = BUNDLE(
        coll,
        name="Geppetto.app",
        icon=ICON,
        bundle_identifier=metadata.BUNDLE_IDENTIFIER,
        version=metadata.numeric_version(_version),
        info_plist={
            "CFBundleName": metadata.APP_NAME,
            "CFBundleDisplayName": metadata.APP_NAME,
            "CFBundleExecutable": "Geppetto",
            # as chaves Apple exigem formato numérico (x.y.z); a versão completa (0.9.7-beta.1) fica em GeppettoVersion
            "CFBundleShortVersionString": metadata.numeric_version(_version),
            "CFBundleVersion": metadata.numeric_version(_version),
            "GeppettoVersion": _version,
            "LSBackgroundOnly": False,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            "LSApplicationCategoryType": "public.app-category.developer-tools",
            "NSHumanReadableCopyright": metadata.COPYRIGHT,
            # a janela carrega http://127.0.0.1 e ws://
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        },
    )
