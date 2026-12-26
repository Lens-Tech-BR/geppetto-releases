"""
Recompila o bootloader do PyInstaller a partir do sdist, na MESMA versão instalada.

    python packaging/build_bootloader.py

Motivo: o bootloader pré-compilado do wheel é idêntico para todo mundo e figura em listas de
reputação/EDR; recompilado com o MSVC local o binário muda. Segue a doc do PyInstaller
(doc/bootloader-building.rst): PYINSTALLER_COMPILE_BOOTLOADER=1, --no-binary=pyinstaller, sem cache.

Segurança do ambiente: primeiro `pip wheel` num diretório temporário (se falhar, nada foi alterado);
só então `pip install --force-reinstall --no-deps <wheel>`. Sem compilador C (vswhere com VC tools,
cl ou gcc), sai com mensagem clara sem alterar nada. Não importa o PyInstaller neste processo
(a versão e os run*.exe são lidos pelo pip/metadados e pelo disco).
"""

import hashlib
import importlib.metadata
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

LOADERS = ("run.exe", "run_d.exe", "runw.exe", "runw_d.exe")


def vswhere_path(env=None) -> "Path | None":
    env = os.environ if env is None else env
    for variable in ("ProgramFiles(x86)", "ProgramFiles"):
        if base := env.get(variable):
            p = Path(base) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
            if p.is_file():
                return p
    return None


def find_compiler(env=None) -> "str | None":
    """Descrição do compilador achado, ou None."""
    env = os.environ if env is None else env
    vswhere = vswhere_path(env)
    if vswhere:
        proc = subprocess.run(
            [str(vswhere), "-latest", "-products", "*", "-requires",
             "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
            capture_output=True, text=True, errors="replace")
        path = proc.stdout.strip()
        if proc.returncode == 0 and path:
            return f"MSVC (Visual Studio em {path.splitlines()[0]})"
    for tool in ("cl", "gcc"):
        if found := shutil.which(tool, path=env.get("PATH")):
            return f"{tool} ({found})"
    return None


def installed_version() -> str:
    return importlib.metadata.version("pyinstaller")


def loader_dir() -> Path:
    dist = importlib.metadata.distribution("pyinstaller")
    return Path(str(dist.locate_file("PyInstaller"))) / "bootloader" / "Windows-64bit-intel"


def loader_hashes() -> dict[str, str]:
    base = loader_dir()
    return {n: hashlib.sha256((base / n).read_bytes()).hexdigest() for n in LOADERS if (base / n).is_file()}


def pip(*args: str, env=None) -> None:
    cmd = [sys.executable, "-m", "pip", *args]
    print("$ " + " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, env=env)


def main() -> int:
    compiler = find_compiler()
    if not compiler:
        print("ERRO: nenhum compilador C encontrado (vswhere com componente VC.Tools, cl ou gcc).\n"
              "Instale o 'Visual Studio Build Tools' com a carga 'Desenvolvimento para desktop com C++' "
              "e rode de novo. Nada foi alterado: o PyInstaller continua instalado como estava.",
              file=sys.stderr)
        return 2
    version = installed_version()
    print(f"Compilador: {compiler}\nPyInstaller instalado: {version}")
    before = loader_hashes()
    env = dict(os.environ, PYINSTALLER_COMPILE_BOOTLOADER="1")
    with tempfile.TemporaryDirectory(prefix="geppetto-bootloader-") as tmp:
        try:
            pip("wheel", "--no-deps", "--no-binary=pyinstaller", "--no-cache-dir",
                "--wheel-dir", tmp, f"pyinstaller=={version}", env=env)
        except subprocess.CalledProcessError as exc:
            print(f"ERRO: a compilação do bootloader falhou (código {exc.returncode}); "
                  "o ambiente não foi alterado.", file=sys.stderr)
            return 1
        wheels = sorted(Path(tmp).glob("pyinstaller-*.whl"))
        if not wheels:
            print("ERRO: pip não gerou o wheel do PyInstaller; ambiente intacto.", file=sys.stderr)
            return 1
        pip("install", "--force-reinstall", "--no-deps", str(wheels[0]))
    after = loader_hashes()
    changed = False
    for name in LOADERS:
        a, b = before.get(name), after.get(name)
        state = "ALTERADO" if a != b else "IGUAL"
        changed |= a != b
        print(f"{name:<12} antes {a} \n{'':<12} depois {b}  [{state}]")
    if installed_version() != version:
        print(f"ERRO: a versão do PyInstaller mudou ({version} -> {installed_version()}).", file=sys.stderr)
        return 1
    if not changed:
        print("ERRO: os bootloaders não mudaram; a recompilação não surtiu efeito.", file=sys.stderr)
        return 1
    print("Bootloader recompilado com sucesso.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
