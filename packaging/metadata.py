"""
Metadados do produto num ponto único (só stdlib): usados pelo spec do PyInstaller (recurso de
versão dos .exe), por build.py (defines do Inno Setup) e pela assinatura (/d e /du).
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

APP_NAME = "Geppetto"
PUBLISHER = "lenstech.com.br"
PUBLISHER_URL = "https://lenstech.com.br"  # AppPublisherURL e /du da assinatura
REPO_URL = "https://github.com/Lens-Tech-BR/geppetto-releases"
APP_DESCRIPTION = "Geppetto - orquestrador de agentes de IA em CLI"
HELPER_DESCRIPTION = "Geppetto - auxiliar de console (servidor MCP e statusLine)"
COPYRIGHT_YEAR = 2026
COPYRIGHT = f"Copyright © {COPYRIGHT_YEAR} {PUBLISHER}"
BUNDLE_IDENTIFIER = "br.com.lenstech.geppetto"

# Pares (nome do arquivo, descrição) dos executáveis próprios; no macOS não há ".exe".
_EXE_SUFFIX = ".exe" if sys.platform == "win32" else ""
EXECUTABLES = {
    f"Geppetto{_EXE_SUFFIX}": APP_DESCRIPTION,
    f"geppetto-helper{_EXE_SUFFIX}": HELPER_DESCRIPTION,
}

_VERSION_FILE = ROOT / "geppetto_app" / "__init__.py"


def version() -> str:
    text = _VERSION_FILE.read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise ValueError(f"Versão não encontrada em {_VERSION_FILE}")
    return match.group(1)


def numeric_version(value: str | None = None) -> str:
    """Núcleo numérico x.y.z (sem `-beta.N`/`+build`): formato exigido por CFBundleShortVersionString."""
    core = re.split(r"[-+]", (value or version()).strip().lstrip("v"), maxsplit=1)[0]
    parts = [int(m.group(0)) for p in core.split(".")[:3] if (m := re.match(r"\d+", p))]
    return ".".join(map(str, (parts + [0, 0, 0])[:3]))


def version_tuple(value: str | None = None) -> tuple[int, int, int, int]:
    """Versão como 4 inteiros (x.y.z.0); sufixos de pré-lançamento (0.9.7-beta.1) são ignorados."""
    core = re.split(r"[-+]", (value or version()).strip().lstrip("v"), maxsplit=1)[0]
    parts = [int(m.group(0)) for p in core.split(".")[:4] if (m := re.match(r"\d+", p))]
    return tuple((parts + [0, 0, 0, 0])[:4])  # type: ignore[return-value]


def version_info(original_filename: str, description: str):
    """VSVersionInfo do PyInstaller (tradução pt-BR 0x0416 / codepage 1200) para um executável."""
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
    )

    ver = version_tuple()
    text = ".".join(map(str, ver))
    strings = [
        ("CompanyName", PUBLISHER),
        ("FileDescription", description),
        ("FileVersion", text),
        ("InternalName", Path(original_filename).stem),
        ("LegalCopyright", COPYRIGHT),
        ("OriginalFilename", original_filename),
        ("ProductName", APP_NAME),
        ("ProductVersion", version()),
    ]
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=ver, prodvers=ver, mask=0x3F, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0),
        kids=[
            StringFileInfo([StringTable("041604b0", [StringStruct(k, v) for k, v in strings])]),
            VarFileInfo([VarStruct("Translation", [0x0416, 1200])]),
        ],
    )
