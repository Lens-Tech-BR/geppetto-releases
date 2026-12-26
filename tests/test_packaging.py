"""Empacotamento: metadados, recurso de versão, alvos de assinatura, contrato de ambiente e ISCC."""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "packaging"
sys.path.insert(0, str(PKG))  # 'packaging' é também o nome de uma lib do pip: importe por caminho

import metadata  # noqa: E402
import signing  # noqa: E402


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"geppetto_pkg_{name}", PKG / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = _load("build")



def static(fn):
    """Teste estático (só lê arquivos): roda em qualquer SO; o resto do módulo é só Windows."""
    fn._static = True
    return fn


@pytest.fixture(autouse=True)
def _windows_only(request):
    if sys.platform != "win32" and not getattr(request.function, "_static", False):
        pytest.skip("empacotamento é só Windows")

PASSWORD = "S3nh@-Secreta-XYZ"


def _unsigned_exe() -> Path:
    import PyInstaller

    return Path(PyInstaller.__file__).parent / "bootloader" / "Windows-64bit-intel" / "run.exe"


@pytest.fixture
def signtool(tmp_path):
    path = tmp_path / "signtool.exe"
    path.write_bytes(b"MZ")
    return str(path)


def _config(signtool, tmp_path, mode, **extra):
    env = {"GEPPETTO_SIGN_MODE": mode, "GEPPETTO_SIGNTOOL": signtool}
    if mode == "pfx":
        pfx = tmp_path / "c.pfx"
        pfx.write_bytes(b"x")
        env.update(GEPPETTO_SIGN_PFX=str(pfx), GEPPETTO_SIGN_PFX_PASSWORD=PASSWORD)
    elif mode == "store":
        env["GEPPETTO_SIGN_CERT_SHA1"] = "ABCDEF0123"
    elif mode == "azure":
        dlib = tmp_path / "Azure.CodeSigning.Dlib.dll"
        dlib.write_bytes(b"x")
        env.update(GEPPETTO_SIGN_AZURE_DLIB=str(dlib), GEPPETTO_SIGN_AZURE_ENDPOINT="https://weu.codesigning.azure.net",
                   GEPPETTO_SIGN_AZURE_ACCOUNT="conta", GEPPETTO_SIGN_AZURE_PROFILE="perfil")
    env.update(extra)
    return signing.load_config(env)


# --- metadados -------------------------------------------------------------------------------

def test_metadata_version_matches_package():
    import geppetto_app

    assert metadata.version() == geppetto_app.__version__
    assert metadata.version_tuple("1.2.3") == (1, 2, 3, 0)
    assert metadata.version_tuple("0.7.0rc1") == (0, 7, 0, 0)
    assert len(metadata.version_tuple()) == 4


def test_metadata_publisher():
    assert metadata.PUBLISHER == "lenstech.com.br"
    assert metadata.PUBLISHER_URL == "https://lenstech.com.br"
    assert "lenstech.com.br" in metadata.COPYRIGHT and "\u00a9" in metadata.COPYRIGHT


def test_version_info_resource():
    info = metadata.version_info("Geppetto.exe", metadata.APP_DESCRIPTION)
    text = str(info)
    for key in ("CompanyName", "FileDescription", "FileVersion", "InternalName", "LegalCopyright",
                "OriginalFilename", "ProductName", "ProductVersion"):
        assert f"StringStruct('{key}'" in text or f'StringStruct("{key}"' in text
    assert "041604b0" in text and "[1046, 1200]" in text
    assert info.ffi.fileVersionMS >> 16 == metadata.version_tuple()[0]


# --- alvos de assinatura ---------------------------------------------------------------------

def test_target_selection(tmp_path):
    shutil_copy = __import__("shutil").copy
    shutil_copy(_unsigned_exe(), tmp_path / "unsigned.exe")
    shutil_copy(sys.executable, tmp_path / "signed.exe")  # python.exe é assinado pela PSF
    (tmp_path / "leia.txt").write_text("x")
    (tmp_path / "fake.dll").write_bytes(b"nao e PE")
    targets = signing.select_targets(tmp_path)
    assert [t.name for t in targets] == ["unsigned.exe"]
    assert signing.is_unsigned_pe(tmp_path / "unsigned.exe")
    assert not signing.is_unsigned_pe(tmp_path / "signed.exe")


# --- contrato de ambiente --------------------------------------------------------------------

def test_no_mode_disables_signing():
    assert signing.load_config({}) is None
    assert signing.load_config({"GEPPETTO_SIGN_MODE": "  "}) is None


@pytest.mark.parametrize("mode,missing", [
    ("azure", "GEPPETTO_SIGN_AZURE_DLIB"), ("store", "GEPPETTO_SIGN_CERT_SHA1"), ("pfx", "GEPPETTO_SIGN_PFX"),
])
def test_mode_without_variables_fails(mode, missing, signtool):
    with pytest.raises(signing.SigningError, match=missing):
        signing.load_config({"GEPPETTO_SIGN_MODE": mode, "GEPPETTO_SIGNTOOL": signtool})


def test_invalid_mode(signtool):
    with pytest.raises(signing.SigningError, match="inválido"):
        signing.load_config({"GEPPETTO_SIGN_MODE": "xyz", "GEPPETTO_SIGNTOOL": signtool})


def test_default_timestamp_urls(signtool, tmp_path):
    assert _config(signtool, tmp_path, "azure").timestamp_url == "http://timestamp.acs.microsoft.com"
    assert _config(signtool, tmp_path, "store").timestamp_url == "http://timestamp.digicert.com"
    custom = _config(signtool, tmp_path, "pfx", GEPPETTO_SIGN_TIMESTAMP_URL="http://tsa.exemplo")
    assert custom.timestamp_url == "http://tsa.exemplo"


def test_allow_untrusted_flag(signtool, tmp_path):
    assert not _config(signtool, tmp_path, "store").allow_untrusted
    assert _config(signtool, tmp_path, "store", GEPPETTO_SIGN_ALLOW_UNTRUSTED="1").allow_untrusted


def test_store_args(signtool, tmp_path):
    args = signing.signtool_args(_config(signtool, tmp_path, "store"), ["a.exe"])
    assert args[:2] == [signtool, "sign"]
    for flag in ("/fd", "/tr", "/td", "/d", "/du"):
        assert flag in args
    assert args[args.index("/du") + 1] == "https://lenstech.com.br"
    assert args[args.index("/sha1") + 1] == "ABCDEF0123" and args[args.index("/s") + 1] == "My"
    assert "/sm" not in args and args[-1] == "a.exe"
    machine = signing.signtool_args(_config(signtool, tmp_path, "store", GEPPETTO_SIGN_CERT_MACHINE="1",
                                            GEPPETTO_SIGN_CERT_STORE="Meu"), ["a.exe"])
    assert "/sm" in machine and machine[machine.index("/s") + 1] == "Meu"


def test_pfx_args_and_password_masking(signtool, tmp_path, capsys, monkeypatch):
    config = _config(signtool, tmp_path, "pfx")
    args = signing.signtool_args(config, ["a.exe"])
    assert args[args.index("/p") + 1] == PASSWORD  # necessário para o signtool...
    assert PASSWORD not in signing.mask(" ".join(args), config)  # ...mas nunca impresso
    assert PASSWORD not in repr(config)
    monkeypatch.setattr(signing.subprocess, "run", lambda cmd, **kw: type(
        "P", (), {"returncode": 1, "stdout": f"erro {PASSWORD}", "stderr": ""})())
    monkeypatch.setattr(signing, "RETRIES", 1)
    with pytest.raises(signing.SigningError) as exc:
        signing._run_signtool(config, ["a.exe"], None)
    assert PASSWORD not in capsys.readouterr().out + str(exc.value)


def test_azure_args_and_metadata(signtool, tmp_path):
    config = _config(signtool, tmp_path, "azure")
    meta = signing.write_azure_metadata(config, tmp_path)
    import json

    assert json.loads(meta.read_text()) == {"Endpoint": "https://weu.codesigning.azure.net",
                                            "CodeSigningAccountName": "conta", "CertificateProfileName": "perfil"}
    args = signing.signtool_args(config, ["a.exe"], meta)
    assert args[args.index("/dlib") + 1].endswith("Azure.CodeSigning.Dlib.dll")
    assert args[args.index("/dmdf") + 1] == str(meta)
    with pytest.raises(signing.SigningError):
        signing.signtool_args(config, ["a.exe"], None)


# --- ISCC e build ----------------------------------------------------------------------------

def test_iscc_command_without_signing():
    cmd = build.iscc_command("ISCC.exe", None)
    assert f"/DAppVersion={metadata.version()}" in cmd
    assert "/DAppPublisher=lenstech.com.br" in cmd
    assert "/DAppPublisherUrl=https://lenstech.com.br" in cmd
    assert f"/DAppSupportUrl={metadata.REPO_URL}" in cmd
    assert "/DSign" not in cmd and cmd[-1].endswith("geppetto.iss")


def _iss_setup() -> dict[str, str]:
    text = (PKG / "geppetto.iss").read_text(encoding="utf-8")
    setup = text.split("[Setup]", 1)[1].split("\n[", 1)[0]
    return dict(line.split("=", 1) for line in setup.splitlines() if "=" in line and not line.startswith(";"))


@static
def test_iss_numeric_directives_never_use_the_full_version():
    setup = _iss_setup()
    for key in ("VersionInfoVersion", "VersionInfoProductVersion"):
        assert setup[key] == "{#AppVersionNumeric}", key
    for key, value in setup.items():
        if key.startswith("VersionInfo") and "Text" not in key and key.endswith("Version"):
            assert "{#AppVersion}" not in value, key
    assert setup["VersionInfoTextVersion"] == "{#AppVersion}"
    assert setup["VersionInfoProductTextVersion"] == "{#AppVersion}"
    assert setup["OutputBaseFilename"] == "Geppetto-Setup-{#AppVersion}"


@static
@pytest.mark.parametrize("version", ["0.9.6", "0.9.6-beta.3", "1.0.0-beta.12"])
def test_iscc_command_defines_resolve_to_valid_inno_values(monkeypatch, version):
    import re

    monkeypatch.setattr(build.metadata, "version", lambda: version)
    cmd = build.iscc_command("ISCC.exe", None)
    defines = dict(c[2:].split("=", 1) for c in cmd if c.startswith("/D") and "=" in c)
    assert defines["AppVersion"] == version
    assert re.fullmatch(r"\d+\.\d+\.\d+\.\d+", defines["AppVersionNumeric"])
    assert defines["AppVersionNumeric"] == ".".join(version.split("-")[0].split(".")) + ".0"
    for key in ("VersionInfoVersion", "VersionInfoProductVersion"):
        resolved = _iss_setup()[key].replace("{#AppVersionNumeric}", defines["AppVersionNumeric"])
        assert re.fullmatch(r"\d+\.\d+\.\d+\.\d+", resolved), (key, resolved)


def test_iscc_command_with_signing(signtool, tmp_path):
    cmd = build.iscc_command("ISCC.exe", _config(signtool, tmp_path, "pfx"), python="C:\\Py\\python.exe")
    assert "/DSign" in cmd
    sign = next(c for c in cmd if c.startswith("/Sgeppetto="))
    assert sign.startswith("/Sgeppetto=$qC:\\Py\\python.exe$q $q") and sign.endswith("signing.py$q sign $f")
    assert PASSWORD not in " ".join(cmd) and '"' not in sign


def test_installer_closes_leftover_processes():
    iss = (PKG / "geppetto.iss").read_text(encoding="utf-8")
    for needle in ("CloseApplications=force", "RestartApplications=no", "function PrepareToInstall(",
                   "function InitializeUninstall", "Win32_Process", "Proc.Terminate()",
                   "<> 'geppetto.exe'", "<> 'unins'"):
        assert needle in iss
    code = " ".join(line for line in iss.split("[Code]", 1)[1].splitlines() if not line.lstrip().startswith("//")).lower()
    assert "powershell" not in code and "taskkill" not in code


def test_inno_compiler_lookup(tmp_path):
    iscc = tmp_path / "Programs" / "Inno Setup 6" / "ISCC.exe"
    iscc.parent.mkdir(parents=True)
    iscc.write_bytes(b"MZ")
    assert build.inno_compiler({"LOCALAPPDATA": str(tmp_path), "PATH": ""}) == str(iscc)
    newer = tmp_path / "Programs" / "Inno Setup 7" / "ISCC.exe"
    newer.parent.mkdir(parents=True)
    newer.write_bytes(b"MZ")
    assert build.inno_compiler({"LOCALAPPDATA": str(tmp_path), "PATH": ""}) == str(newer)
    with pytest.raises(FileNotFoundError):
        build.inno_compiler({"PATH": ""})


def test_run_never_echoes_password(monkeypatch, capsys):
    monkeypatch.setenv("GEPPETTO_SIGN_PFX_PASSWORD", PASSWORD)
    monkeypatch.setattr(build.subprocess, "run", lambda *a, **k: None)
    build.run(["x", f"/p{PASSWORD}"], ROOT)
    assert PASSWORD not in capsys.readouterr().out


def test_checksums(tmp_path):
    (tmp_path / "Geppetto").mkdir()
    a = tmp_path / "Geppetto" / "a.exe"
    a.write_bytes(b"abc")
    out = build.write_checksums([a], tmp_path)
    assert out.read_text().strip() == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  Geppetto/a.exe")


def test_checksum_files_only_installer_when_present(tmp_path):
    setup = tmp_path / "Geppetto-Setup-1.0.0.exe"
    exes = [tmp_path / "Geppetto.exe", tmp_path / "geppetto-helper.exe"]
    assert build.checksum_files(setup, exes) == [setup]
    assert build.checksum_files(None, exes) == exes


def test_write_checksums_installer_only_has_one_line(tmp_path):
    setup = tmp_path / "Geppetto-Setup-1.0.0.exe"
    setup.write_bytes(b"abc")
    out = build.write_checksums(build.checksum_files(setup, [tmp_path / "x.exe"]), tmp_path)
    lines = out.read_text().strip().splitlines()
    assert len(lines) == 1 and lines[0].endswith("  Geppetto-Setup-1.0.0.exe")
