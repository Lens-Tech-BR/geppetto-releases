"""Empacotamento macOS: funções puras de packaging/build.py e metadata (rodam em qualquer plataforma)."""

import importlib.util
import plistlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "packaging"
sys.path.insert(0, str(PKG))  # 'packaging' é também o nome de uma lib do pip: importe por caminho


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"geppetto_pkg_mac_{name}", PKG / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = _load("build")

VERSION = "1.2.3"


def _fake_app(tmp_path: Path, version: str = VERSION) -> Path:
    app = tmp_path / "Geppetto.app"
    macos = app / "Contents" / "MacOS"
    macos.mkdir(parents=True)
    for name in ("Geppetto", "geppetto-helper"):
        (macos / name).write_bytes(b"\xcf\xfa\xed\xfe")
    numeric = build.metadata.numeric_version(version)
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
        "GeppettoVersion": version, "CFBundleShortVersionString": numeric, "CFBundleVersion": numeric}))
    ui = app / "Contents" / "Resources" / "ui"
    ui.mkdir(parents=True)
    (ui / "index.html").write_text("<html></html>", encoding="utf-8")
    return app


def _problems(app: Path, version: str = VERSION) -> str:
    with pytest.raises(build.BuildError) as exc:
        build.validate_app_bundle(app, version)
    return str(exc.value)


def test_bundle_ok(tmp_path):
    build.validate_app_bundle(_fake_app(tmp_path), VERSION)


def test_bundle_sem_helper(tmp_path):
    app = _fake_app(tmp_path)
    (app / "Contents" / "MacOS" / "geppetto-helper").unlink()
    assert "geppetto-helper" in _problems(app)


def test_bundle_versao_divergente(tmp_path):
    assert "GeppettoVersion" in _problems(_fake_app(tmp_path, "0.0.1"))


def test_bundle_beta_ok(tmp_path):
    app = _fake_app(tmp_path, "1.2.3-beta.2")
    info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    assert info["CFBundleShortVersionString"] == "1.2.3" and info["GeppettoVersion"] == "1.2.3-beta.2"
    build.validate_app_bundle(app, "1.2.3-beta.2")


def test_bundle_beta_com_plist_completo_em_chave_apple_falha(tmp_path):
    app = _fake_app(tmp_path, "1.2.3-beta.2")
    plist = app / "Contents" / "Info.plist"
    info = plistlib.loads(plist.read_bytes())
    info["CFBundleShortVersionString"] = "1.2.3-beta.2"
    plist.write_bytes(plistlib.dumps(info))
    assert "CFBundleShortVersionString" in _problems(app, "1.2.3-beta.2")


def test_bundle_sem_plist(tmp_path):
    app = _fake_app(tmp_path)
    (app / "Contents" / "Info.plist").unlink()
    assert "Info.plist ausente" in _problems(app)


def test_bundle_sem_ui(tmp_path):
    app = _fake_app(tmp_path)
    (app / "Contents" / "Resources" / "ui" / "index.html").unlink()
    assert "index.html" in _problems(app)


@pytest.mark.parametrize("leftover", ["winpty.dll", "OpenConsole.exe", "winpty-agent.exe"])
def test_bundle_com_restos_do_windows(tmp_path, leftover):
    app = _fake_app(tmp_path)
    (app / "Contents" / "Frameworks").mkdir()
    (app / "Contents" / "Frameworks" / leftover).write_bytes(b"MZ")
    assert leftover in _problems(app)


def test_nome_do_dmg():
    assert build.dmg_name("0.7.0", "arm64") == "Geppetto-0.7.0-macos-arm64.dmg"
    assert build.dmg_name("0.7.0").startswith("Geppetto-0.7.0-macos-")


def test_comandos_codesign(tmp_path):
    app = tmp_path / "Geppetto.app"
    sign, verify = build.codesign_commands(app)
    assert sign == ["codesign", "--force", "--deep", "--sign", "-", str(app)]
    assert verify == ["codesign", "--verify", "--deep", "--strict", str(app)]


def test_dmg_settings(tmp_path):
    app = tmp_path / "Geppetto.app"
    bg = tmp_path / "background.png"
    icon = tmp_path / "geppetto.icns"
    settings = build.dmg_settings(app, bg, icon)

    # Janela 660x420
    assert settings["window_rect"][1] == (660, 420)
    # Ícone 128 e texto 13 embaixo
    assert settings["icon_size"] == 128
    assert settings["text_size"] == 13
    assert settings["label_pos"] == "bottom"
    # Sem hide_extensions nem create_hook (Finder já esconde .app; hook apagava FinderInfo)
    assert "hide_extensions" not in settings
    assert "create_hook" not in settings
    # Background e icon apontando para os caminhos dados
    assert Path(settings["background"]) == bg
    assert Path(settings["icon"]) == icon
    # Formato UDZO
    assert settings["format"] == "UDZO"
    # Chaves e posições batem com files e symlinks
    assert settings["files"] == [str(app)]
    assert "Applications" in settings["symlinks"]
    assert settings["symlinks"]["Applications"] == "/Applications"
    assert set(settings["icon_locations"].keys()) == {"Geppetto.app", "Applications"}
    assert settings["icon_locations"]["Geppetto.app"] == (170, 230)
    assert settings["icon_locations"]["Applications"] == (490, 230)
    # Barras e abas desligadas
    assert settings["show_status_bar"] is False
    assert settings["show_tab_view"] is False
    assert settings["show_toolbar"] is False
    assert settings["show_pathbar"] is False
    assert settings["show_sidebar"] is False
    assert settings["default_view"] == "icon-view"


def _png_dimensions(path: Path) -> tuple[int, int]:
    import struct
    data = path.read_bytes()
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError(f"PNG inválido: {path}")
    return struct.unpack(">II", data[16:24])


def test_dimensoes_png_background():
    bg_1x = PKG / "dmg" / "background.png"
    bg_2x = PKG / "dmg" / "background@2x.png"
    if not (bg_1x.is_file() and bg_2x.is_file()):
        pytest.skip("PNGs de packaging/dmg não encontrados (arte em geração)")
    assert _png_dimensions(bg_1x) == (660, 420)
    assert _png_dimensions(bg_2x) == (1320, 840)


def test_make_dmg_icone_padrao():
    import inspect
    sig = inspect.signature(build.make_dmg)
    assert sig.parameters["icon"].default == build.DMG_ICON
    assert not hasattr(build, "ICON")


def test_make_dmg_sem_fundo_falha(tmp_path):
    app = tmp_path / "Geppetto.app"
    dmg = tmp_path / "Geppetto.dmg"
    fundo_inexistente = tmp_path / "inexistente.png"
    with pytest.raises(build.BuildError, match="não encontrada"):
        build.make_dmg(app, dmg, background=fundo_inexistente)


def test_checksums_por_plataforma():
    assert build.checksums_name("win32") == "SHA256SUMS.txt"
    assert build.checksums_name("darwin") == "SHA256SUMS-macos.txt"
    assert build.checksums_name("win32") != build.checksums_name("darwin")


def test_executaveis_por_plataforma():
    import metadata

    suffix = ".exe" if sys.platform == "win32" else ""
    assert set(metadata.EXECUTABLES) == {f"Geppetto{suffix}", f"geppetto-helper{suffix}"}


# --- Ícones nativos da marca (gerados por packaging/make_icon.py a partir de logo.svg / logo-small.svg) ---

PNG_SIG = b"\x89PNG\r\n\x1a\n"


def test_svgs_oficiais_da_marca_existem():
    for name in ("logo.svg", "logo-small.svg"):
        svg = PKG / name
        assert svg.is_file(), name
        assert svg.read_text(encoding="utf-8").lstrip().startswith("<svg")


def test_icns_estrutura():
    import struct

    data = (PKG / "geppetto.icns").read_bytes()
    assert data[:4] == b"icns"
    (total,) = struct.unpack(">I", data[4:8])
    assert total == len(data)
    types = set()
    pos = 8
    while pos < total:
        kind = data[pos : pos + 4]
        (length,) = struct.unpack(">I", data[pos + 4 : pos + 8])
        assert length >= 8
        types.add(kind)
        pos += length
    assert pos == total
    assert {b"ic07", b"ic08", b"ic09", b"ic10"} <= types  # 128, 256, 512 e 1024 px (Retina)


def test_ico_estrutura():
    import struct

    data = (PKG / "geppetto.ico").read_bytes()
    assert data[:4] == b"\x00\x00\x01\x00"
    (count,) = struct.unpack("<H", data[4:6])
    sizes = set()
    for i in range(count):
        w, h, _colors, _res, planes, bpp, size, offset = struct.unpack("<BBBBHHII", data[6 + 16 * i : 22 + 16 * i])
        assert (planes, bpp) == (1, 32)
        side = w or 256
        assert (h or 256) == side
        png = data[offset : offset + size]
        assert len(png) == size
        assert png[:8] == PNG_SIG
        ihdr_w, ihdr_h = struct.unpack(">II", png[16:24])
        assert (ihdr_w, ihdr_h) == (side, side)
        sizes.add(side)
    assert count == 7
    assert sizes == {16, 24, 32, 48, 64, 128, 256}


def test_ui_usa_svgs_oficiais_da_marca():
    """favicon e logo da UI são cópias exatas dos SVGs oficiais de packaging/ (sem o antigo roxo do Vite)."""
    root = PKG.parent
    pares = (
        (root / "ui" / "public" / "favicon.svg", PKG / "logo-small.svg"),
        (root / "ui" / "src" / "assets" / "logo.svg", PKG / "logo.svg"),
    )
    for ui_svg, oficial in pares:
        assert ui_svg.is_file(), ui_svg
        texto = ui_svg.read_text(encoding="utf-8")
        assert "<title>Geppetto</title>" in texto
        assert "#863bff" not in texto.lower()
        assert texto == oficial.read_text(encoding="utf-8")
