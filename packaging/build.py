"""
Gera o executável: compila a interface (ui/dist) e empacota com PyInstaller.

    python packaging/build.py [--installer]

Windows: dist/Geppetto/Geppetto.exe; com --installer, dist/Geppetto-Setup-<versão>.exe, e sempre
dist/SHA256SUMS.txt. Depois do PyInstaller o bundle é validado (falha se faltar algo); a
assinatura Authenticode é opcional (GEPPETTO_SIGN_MODE, ver packaging/signing.py) e acontece
ANTES do Inno Setup.

macOS: dist/Geppetto.app (assinatura ad-hoc, sem notarização); com --installer,
dist/Geppetto-<versão>-macos-<arch>.dmg (com janela personalizada montada via dmgbuild), e sempre
dist/SHA256SUMS-macos.txt (os dois sistemas sobem no mesmo release, então os nomes não podem colidir).
"""

import argparse
import hashlib
import os
import platform
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import metadata  # noqa: E402
import signing  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
BUNDLE = DIST / "Geppetto"
APP = DIST / "Geppetto.app"
MACOS_EXECUTABLES = ("Geppetto", "geppetto-helper")  # em Contents/MacOS, sem ".exe"
MACOS = sys.platform == "darwin"
INNO_FOLDERS = ("Inno Setup 7", "Inno Setup 6")

# Layout do DMG macOS (janela personalizada via dmgbuild)
DMG_WINDOW = (660, 420)
DMG_ICON_SIZE = 128
DMG_TEXT_SIZE = 13
DMG_APP_POS = (170, 230)
DMG_APPS_POS = (490, 230)
DMG_BACKGROUND = ROOT / "packaging" / "dmg" / "background.png"
DMG_ICON = ROOT / "packaging" / "geppetto.icns"


class BuildError(RuntimeError):
    pass


def secret_values() -> list[str]:
    return [v for name in signing.SECRET_VARS if (v := os.environ.get(name))]


def redact(text: str) -> str:
    for secret in secret_values():
        text = text.replace(secret, "********")
    return text


def run(cmd: list[str], cwd: Path) -> None:
    print(f"$ {redact(' '.join(cmd))}", flush=True)
    subprocess.run(cmd, cwd=cwd, check=True, shell=sys.platform == "win32" and cmd[0] == "npm")


def check_python_version() -> None:
    wanted = (ROOT / ".python-version").read_text(encoding="utf-8").strip() if (ROOT / ".python-version").is_file() else ""
    current = f"{sys.version_info.major}.{sys.version_info.minor}"
    if wanted and wanted != current:
        print(f"AVISO: .python-version pede Python {wanted}, mas este é {current}. "
              "O bundle muda com a versão do Python; use o mesmo da CI.", flush=True)


def inno_compiler(env=None) -> str:
    """Localiza o ISCC.exe: PATH, %LOCALAPPDATA%\\Programs, Program Files (x86) e Program Files."""
    env = os.environ if env is None else env
    candidates = [shutil.which("ISCC.exe", path=env.get("PATH"))]
    for variable in ("LOCALAPPDATA", "ProgramFiles(x86)", "ProgramFiles"):
        base = env.get(variable)
        if not base:
            continue
        root = Path(base) / "Programs" if variable == "LOCALAPPDATA" else Path(base)
        candidates += [str(root / folder / "ISCC.exe") for folder in INNO_FOLDERS]
        # Versões futuras ("Inno Setup 8", ...): qualquer pasta "Inno Setup N" com N >= 6.
        if root.is_dir():
            for d in sorted(root.glob("Inno Setup *"), reverse=True):
                if d.name not in INNO_FOLDERS and d.name.rsplit(" ", 1)[-1].isdigit() and int(d.name.rsplit(" ", 1)[-1]) >= 6:
                    candidates.append(str(d / "ISCC.exe"))
    compiler = next((c for c in candidates if c and Path(c).is_file()), None)
    if not compiler:
        raise FileNotFoundError(
            "Inno Setup (6 ou mais nova) não encontrado. Instale-o (winget install JRSoftware.InnoSetup) "
            "antes de usar --installer.")
    return compiler


def iscc_command(compiler: str, config: "signing.SignConfig | None" = None, python: str | None = None) -> list[str]:
    """Linha de comando do ISCC. Nenhum segredo: com assinatura, o Inno chama signing.py (que lê o ambiente)."""
    version = metadata.version()
    numeric = ".".join(map(str, metadata.version_tuple()))
    cmd = [
        compiler,
        f"/DAppVersion={version}",
        f"/DAppVersionNumeric={numeric}",
        f"/DAppPublisher={metadata.PUBLISHER}",
        f"/DAppPublisherUrl={metadata.PUBLISHER_URL}",
        f"/DAppSupportUrl={metadata.REPO_URL}",
        f"/DAppDescription={metadata.APP_DESCRIPTION}",
        f"/DAppCopyright={metadata.COPYRIGHT}",
    ]
    if config is not None:
        python = python or sys.executable
        script = ROOT / "packaging" / "signing.py"
        cmd += ["/DSign", f"/Sgeppetto=$q{python}$q $q{script}$q sign $f"]
    return cmd + [str(ROOT / "packaging" / "geppetto.iss")]


def _resource_strings(pe) -> dict[str, str]:
    result: dict[str, str] = {}
    for info in getattr(pe, "FileInfo", []) or []:
        for entry in info:
            for table in getattr(entry, "StringTable", []) or []:
                for key, value in table.entries.items():
                    result[key.decode(errors="replace")] = value.decode(errors="replace")
    return result


def validate_exe(path: Path, version: str) -> list[str]:
    import pefile

    problems = []
    pe = pefile.PE(str(path))
    try:
        strings = _resource_strings(pe)
        for key in ("FileVersion", "ProductVersion"):
            expected = ".".join(map(str, metadata.version_tuple(version))) if key == "FileVersion" else version
            if strings.get(key) != expected:
                problems.append(f"{path.name}: {key}={strings.get(key)!r}, esperado {expected!r}")
        resource = getattr(pe, "DIRECTORY_ENTRY_RESOURCE", None)
        types = {e.id for e in resource.entries} if resource else set()
        if pefile.RESOURCE_TYPE["RT_GROUP_ICON"] not in types:
            problems.append(f"{path.name}: sem ícone")
    finally:
        pe.close()
    return problems


def validate_bundle(bundle: Path, version: str) -> None:
    """Falha (BuildError) se faltar algo essencial no bundle do PyInstaller."""
    problems = []
    names = {p.name.lower() for p in bundle.rglob("*") if p.is_file()}
    if "winpty-agent.exe" in names:
        problems.append("winpty-agent.exe não deveria estar no bundle")
    for required in ("winpty.dll", "conpty.dll", "openconsole.exe"):
        if required not in names:
            problems.append(f"{required} ausente do bundle")
    for exe in metadata.EXECUTABLES:
        path = bundle / exe
        if not path.is_file():
            problems.append(f"{exe} ausente do bundle")
        else:
            problems += validate_exe(path, version)
    if problems:
        raise BuildError("Bundle inválido:\n  " + "\n  ".join(problems))
    print("Bundle validado: sem winpty-agent.exe; winpty.dll, conpty.dll e OpenConsole.exe presentes; "
          "executáveis com versão e ícone.", flush=True)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def checksums_name(platform_name: str | None = None) -> str:
    """Windows e macOS sobem no mesmo release: os arquivos de checksum não podem colidir."""
    return "SHA256SUMS-macos.txt" if (platform_name or sys.platform) == "darwin" else "SHA256SUMS.txt"


def checksum_files(installer: Path | None, executables: list[Path]) -> list[Path]:
    """Com instalador, o arquivo de checksum lista SÓ ele (é o que vai para o release e para a API).

    Sem instalador (build local), lista os executáveis para conferência.
    """
    return [installer] if installer else list(executables)


def write_checksums(files: list[Path], dist: Path) -> Path:
    lines = [f"{sha256(f)}  {f.relative_to(dist).as_posix()}" for f in files]
    out = dist / checksums_name()
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\nSHA-256:\n" + "\n".join(lines), flush=True)
    return out


# ---- macOS ---------------------------------------------------------------------------------------

def dmg_name(version: str, arch: str | None = None) -> str:
    return f"Geppetto-{version}-macos-{arch or platform.machine()}.dmg"


def codesign_commands(app: Path) -> list[list[str]]:
    """Assinatura ad-hoc do bundle inteiro e a verificação (sem identidade: não é notarizado)."""
    return [
        ["codesign", "--force", "--deep", "--sign", "-", str(app)],
        ["codesign", "--verify", "--deep", "--strict", str(app)],
    ]


def validate_app_bundle(app: Path, version: str) -> None:
    """Falha (BuildError) se faltar algo essencial no Geppetto.app."""
    problems = []
    for exe in MACOS_EXECUTABLES:
        if not (app / "Contents" / "MacOS" / exe).is_file():
            problems.append(f"Contents/MacOS/{exe} ausente")
    plist = app / "Contents" / "Info.plist"
    if not plist.is_file():
        problems.append("Contents/Info.plist ausente")
    else:
        info = plistlib.loads(plist.read_bytes())
        numeric = metadata.numeric_version(version)
        # GeppettoVersion = versão completa (0.9.7-beta.1); as chaves Apple são só numéricas (x.y.z)
        expected = {"GeppettoVersion": version, "CFBundleShortVersionString": numeric, "CFBundleVersion": numeric}
        for key, want in expected.items():
            if info.get(key) != want:
                problems.append(f"Info.plist: {key}={info.get(key)!r}, esperado {want!r}")
    if not next(app.glob("Contents/*/ui/index.html"), None):
        problems.append("index.html da interface ausente (Contents/Resources/ui)")
    problems += [f"{p.relative_to(app).as_posix()} não deveria estar no bundle" for p in app.rglob("*")
                 if p.is_file() and (p.name.lower().endswith(".exe") or "winpty" in p.name.lower())]
    if problems:
        raise BuildError("Bundle inválido:\n  " + "\n  ".join(problems))
    print("Bundle validado: executáveis, Info.plist com a versão e a interface presentes; sem winpty/.exe.",
          flush=True)


def dmg_settings(app: Path, background: Path, icon: Path) -> dict:
    """Configurações puras do dmgbuild (layout, ícones, fundo e janela)."""
    app_path = Path(app)
    app_name = app_path.name
    return {
        "files": [str(app_path)],
        "symlinks": {"Applications": "/Applications"},
        "icon_locations": {
            app_name: DMG_APP_POS,
            "Applications": DMG_APPS_POS,
        },
        "background": str(background),
        "icon": str(icon),
        "window_rect": ((100, 100), DMG_WINDOW),
        "icon_size": DMG_ICON_SIZE,
        "text_size": DMG_TEXT_SIZE,
        "label_pos": "bottom",
        "show_status_bar": False,
        "show_tab_view": False,
        "show_toolbar": False,
        "show_pathbar": False,
        "show_sidebar": False,
        "default_view": "icon-view",
        "format": "UDZO",
    }


def make_dmg(app: Path, dmg: Path, background: Path = DMG_BACKGROUND, icon: Path = DMG_ICON) -> None:
    """DMG com layout personalizado: fundo de teatro de marionetes, ícones posicionados e ícone do volume."""
    background = Path(background)
    icon = Path(icon)
    if not background.is_file():
        raise BuildError(
            f"Arte de fundo do DMG não encontrada: {background}. "
            "Gere com: python packaging/make_dmg_background.py"
        )
    import dmgbuild

    settings = dmg_settings(app, background, icon)
    dmg = Path(dmg)
    dmg.parent.mkdir(parents=True, exist_ok=True)
    try:
        dmgbuild.build_dmg(str(dmg), metadata.APP_NAME, settings=settings)
    except Exception as exc:
        raise BuildError(f"Falha ao gerar DMG com dmgbuild: {exc}") from exc


def main_macos(args) -> int:
    check_python_version()
    print("AVISO: o app recebe assinatura ad-hoc e NÃO é notarizado; o Gatekeeper pede liberação "
          "(xattr -dr com.apple.quarantine Geppetto.app).", flush=True)
    ui = ROOT / "ui"
    if not (ui / "node_modules").exists():
        run(["npm", "ci"], ui)
    run(["npm", "run", "build"], ui)
    shutil.rmtree(ROOT / "build" / "geppetto", ignore_errors=True)
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", str(DIST), "--workpath", str(ROOT / "build"),
         str(ROOT / "packaging" / "geppetto.spec")], ROOT)
    shutil.rmtree(ROOT / "build", ignore_errors=True)

    version = metadata.version()
    try:
        validate_app_bundle(APP, version)
        for cmd in codesign_commands(APP):
            run(cmd, ROOT)
        dmg = DIST / dmg_name(version) if args.installer else None
        if dmg:
            make_dmg(APP, dmg)
    except (BuildError, subprocess.CalledProcessError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1

    print(f"\nPronto: {APP}")
    if dmg:
        print(f"Instalador: {dmg}")
    files = checksum_files(dmg, [APP / "Contents" / "MacOS" / exe for exe in MACOS_EXECUTABLES])
    print(f"Checksums: {write_checksums(files, DIST)}")
    print("\nRESUMO: assinatura ad-hoc (NÃO notarizado)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Compila o Geppetto (Windows ou macOS)")
    parser.add_argument("--installer", action="store_true", help="gera também o instalador (Windows: Inno Setup; macOS: .dmg)")
    args = parser.parse_args()
    if MACOS:
        return main_macos(args)

    check_python_version()
    try:
        config = signing.load_config()  # erro claro antes de compilar
    except signing.SigningError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1
    if config is None:
        print("AVISO: GEPPETTO_SIGN_MODE não definido; o build NÃO será assinado.", flush=True)
    compiler = inno_compiler() if args.installer else None

    ui = ROOT / "ui"
    if not (ui / "node_modules").exists():
        run(["npm", "ci"], ui)
    run(["npm", "run", "build"], ui)
    shutil.rmtree(ROOT / "build" / "geppetto", ignore_errors=True)
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", str(DIST), "--workpath", str(ROOT / "build"),
         str(ROOT / "packaging" / "geppetto.spec")], ROOT)
    # Remove pasta intermediária de build para evitar execução acidental de executáveis incompletos
    shutil.rmtree(ROOT / "build", ignore_errors=True)

    version = metadata.version()
    try:
        validate_bundle(BUNDLE, version)
        if config is not None:
            signing.sign_paths([BUNDLE], config)
        setup = None
        if compiler:
            run(iscc_command(compiler, config), ROOT)
            setup = DIST / f"Geppetto-Setup-{version}.exe"
            if config is not None:
                signing.verify([setup], config)
    except (BuildError, signing.SigningError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1

    print(f"\nPronto: {BUNDLE / 'Geppetto.exe'}")
    if setup:
        print(f"Instalador: {setup}")
    files = checksum_files(setup, [BUNDLE / "Geppetto.exe", BUNDLE / "geppetto-helper.exe"])
    sums = write_checksums(files, DIST)
    print(f"Checksums: {sums}")
    if config is not None:
        extra = " (certificado NÃO confiável: GEPPETTO_SIGN_ALLOW_UNTRUSTED=1)" if config.allow_untrusted else ""
        print(f"\nRESUMO: ASSINADO (modo {config.mode}, TSA {config.timestamp_url}){extra}")
    else:
        print("\nRESUMO: NÃO ASSINADO (defina GEPPETTO_SIGN_MODE para assinar; ver packaging/signing.py)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
