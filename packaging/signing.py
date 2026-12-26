"""
Assinatura Authenticode OPCIONAL do Geppetto (módulo + CLI).

    python packaging/signing.py sign <arquivo|pasta>...   assina (pasta: só PEs sem assinatura)
    python packaging/signing.py status <pasta|arquivo>    mostra a assinatura de cada PE

Configuração só por variáveis de ambiente (nunca por argumento, para não vazar segredos):

    GEPPETTO_SIGN_MODE            azure | store | pfx. Ausente/vazio: não assina (só avisa).
    GEPPETTO_SIGN_TIMESTAMP_URL   padrão: azure -> http://timestamp.acs.microsoft.com;
                                  store/pfx -> http://timestamp.digicert.com
    GEPPETTO_SIGNTOOL             caminho do signtool.exe (senão PATH, depois Windows Kits\\10\\bin)
    GEPPETTO_SIGN_ALLOW_UNTRUSTED 1: status diferente de Valid só avisa (certificado autoassinado)

    azure (Artifact Signing, ex-Trusted Signing; pacote NuGet Microsoft.ArtifactSigning.Client):
        GEPPETTO_SIGN_AZURE_DLIB      caminho do Azure.CodeSigning.Dlib.dll (bin\\x64)
        GEPPETTO_SIGN_AZURE_ENDPOINT  https://<região>.codesigning.azure.net
        GEPPETTO_SIGN_AZURE_ACCOUNT   CodeSigningAccountName
        GEPPETTO_SIGN_AZURE_PROFILE   CertificateProfileName
        Autenticação: credenciais padrão do Azure (azure/login OIDC ou AZURE_TENANT_ID/
        AZURE_CLIENT_ID/AZURE_CLIENT_SECRET).
    store: GEPPETTO_SIGN_CERT_SHA1 [GEPPETTO_SIGN_CERT_STORE=My] [GEPPETTO_SIGN_CERT_MACHINE=1]
    pfx:   GEPPETTO_SIGN_PFX, GEPPETTO_SIGN_PFX_PASSWORD (testes/legado)
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import metadata  # noqa: E402

PE_SUFFIXES = {".exe", ".dll", ".pyd"}
BATCH_SIZE = 25
RETRIES = 3
RETRY_DELAY = 5.0
DEFAULT_TSA = {"azure": "http://timestamp.acs.microsoft.com", "store": "http://timestamp.digicert.com",
               "pfx": "http://timestamp.digicert.com"}
REQUIRED = {
    "azure": ["GEPPETTO_SIGN_AZURE_DLIB", "GEPPETTO_SIGN_AZURE_ENDPOINT", "GEPPETTO_SIGN_AZURE_ACCOUNT",
              "GEPPETTO_SIGN_AZURE_PROFILE"],
    "store": ["GEPPETTO_SIGN_CERT_SHA1"],
    "pfx": ["GEPPETTO_SIGN_PFX", "GEPPETTO_SIGN_PFX_PASSWORD"],
}
SECRET_VARS = ("GEPPETTO_SIGN_PFX_PASSWORD",)


class SigningError(RuntimeError):
    pass


@dataclass
class SignConfig:
    mode: str
    timestamp_url: str
    signtool: str
    allow_untrusted: bool
    env: dict = field(repr=False, default_factory=dict)

    def secrets(self) -> list[str]:
        return [v for k in SECRET_VARS if (v := self.env.get(k))]


def load_config(env=None) -> "SignConfig | None":
    """None se a assinatura está desativada; SigningError se o modo está incompleto."""
    env = os.environ if env is None else env
    mode = (env.get("GEPPETTO_SIGN_MODE") or "").strip().lower()
    if not mode:
        return None
    if mode not in REQUIRED:
        raise SigningError(f"GEPPETTO_SIGN_MODE inválido: {mode!r} (use azure, store ou pfx).")
    missing = [name for name in REQUIRED[mode] if not (env.get(name) or "").strip()]
    if missing:
        raise SigningError(f"GEPPETTO_SIGN_MODE={mode} exige as variáveis: {', '.join(missing)}")
    if mode == "azure" and not Path(env["GEPPETTO_SIGN_AZURE_DLIB"]).is_file():
        raise SigningError(f"GEPPETTO_SIGN_AZURE_DLIB não existe: {env['GEPPETTO_SIGN_AZURE_DLIB']}")
    if mode == "pfx" and not Path(env["GEPPETTO_SIGN_PFX"]).is_file():
        raise SigningError(f"GEPPETTO_SIGN_PFX não existe: {env['GEPPETTO_SIGN_PFX']}")
    return SignConfig(
        mode=mode,
        timestamp_url=(env.get("GEPPETTO_SIGN_TIMESTAMP_URL") or "").strip() or DEFAULT_TSA[mode],
        signtool=find_signtool(env),
        allow_untrusted=(env.get("GEPPETTO_SIGN_ALLOW_UNTRUSTED") or "").strip() == "1",
        env=dict(env),
    )


def find_signtool(env=None) -> str:
    env = os.environ if env is None else env
    explicit = (env.get("GEPPETTO_SIGNTOOL") or "").strip()
    if explicit:
        if not Path(explicit).is_file():
            raise SigningError(f"GEPPETTO_SIGNTOOL não existe: {explicit}")
        return explicit
    if found := shutil.which("signtool.exe", path=env.get("PATH")):
        return found
    for variable in ("ProgramFiles(x86)", "ProgramFiles"):
        base = env.get(variable)
        bin_dir = Path(base) / "Windows Kits" / "10" / "bin" if base else None
        if not bin_dir or not bin_dir.is_dir():
            continue
        versions = sorted((d for d in bin_dir.iterdir() if d.is_dir() and d.name[:1].isdigit()),
                          key=lambda d: tuple(int(p) if p.isdigit() else 0 for p in d.name.split(".")), reverse=True)
        for d in versions:
            if (d / "x64" / "signtool.exe").is_file():
                return str(d / "x64" / "signtool.exe")
    raise SigningError("signtool.exe não encontrado: defina GEPPETTO_SIGNTOOL, ponha-o no PATH ou instale o Windows SDK.")


def write_azure_metadata(config: SignConfig, directory: Path) -> Path:
    path = directory / "metadata.json"
    path.write_text(json.dumps({
        "Endpoint": config.env["GEPPETTO_SIGN_AZURE_ENDPOINT"],
        "CodeSigningAccountName": config.env["GEPPETTO_SIGN_AZURE_ACCOUNT"],
        "CertificateProfileName": config.env["GEPPETTO_SIGN_AZURE_PROFILE"],
    }, indent=2), encoding="utf-8")
    return path


def signtool_args(config: SignConfig, files: list[str], metadata_json: "Path | None" = None) -> list[str]:
    """Argumentos completos do `signtool sign` para um lote (a senha do pfx vai em /p; use mask() ao imprimir)."""
    args = [config.signtool, "sign", "/fd", "SHA256", "/tr", config.timestamp_url, "/td", "SHA256",
            "/d", metadata.APP_NAME, "/du", metadata.PUBLISHER_URL]
    env = config.env
    if config.mode == "azure":
        if metadata_json is None:
            raise SigningError("metadata.json ausente para o modo azure.")
        args += ["/dlib", env["GEPPETTO_SIGN_AZURE_DLIB"], "/dmdf", str(metadata_json)]
    elif config.mode == "store":
        args += ["/sha1", env["GEPPETTO_SIGN_CERT_SHA1"], "/s", env.get("GEPPETTO_SIGN_CERT_STORE") or "My"]
        if (env.get("GEPPETTO_SIGN_CERT_MACHINE") or "").strip() == "1":
            args.append("/sm")
    else:
        args += ["/f", env["GEPPETTO_SIGN_PFX"], "/p", env["GEPPETTO_SIGN_PFX_PASSWORD"]]
    return args + files


def mask(text: str, config: SignConfig) -> str:
    for secret in config.secrets():
        text = text.replace(secret, "********")
    return text


def is_unsigned_pe(path: Path) -> bool:
    """True se o PE não tem assinatura Authenticode embutida (diretório de segurança vazio)."""
    import pefile

    pe = pefile.PE(str(path), fast_load=True)
    try:
        entry = pe.OPTIONAL_HEADER.DATA_DIRECTORY[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_SECURITY"]]
        return entry.VirtualAddress == 0 or entry.Size == 0
    finally:
        pe.close()


def is_pe(path: Path) -> bool:
    if path.suffix.lower() not in PE_SUFFIXES or not path.is_file():
        return False
    with open(path, "rb") as f:
        return f.read(2) == b"MZ"


def select_targets(root: Path) -> list[Path]:
    """Todo .exe/.dll/.pyd sem assinatura embutida sob root (ou o próprio arquivo)."""
    candidates = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
    found = []
    for p in candidates:
        if is_pe(p):
            try:
                if is_unsigned_pe(p):
                    found.append(p)
            except Exception:  # PE malformado/não nativo: deixa como está
                continue
    return found


def _run_signtool(config: SignConfig, files: list[str], metadata_json: "Path | None") -> None:
    cmd = signtool_args(config, files, metadata_json)
    shown = mask(" ".join(f'"{c}"' if " " in c else c for c in cmd), config)
    print(f"$ {shown}", flush=True)
    last = ""
    for attempt in range(1, RETRIES + 1):
        proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
        out = mask((proc.stdout or "") + (proc.stderr or ""), config).strip()
        if proc.returncode == 0:
            if out:
                print(out, flush=True)
            return
        last = out
        print(f"  tentativa {attempt}/{RETRIES} falhou (código {proc.returncode}):\n{out}", flush=True)
        if attempt < RETRIES:
            time.sleep(RETRY_DELAY)
    raise SigningError(f"signtool falhou após {RETRIES} tentativas:\n{last}")


def get_signatures(files: list[Path]) -> list[dict]:
    """Get-AuthenticodeSignature em lote -> [{Path, Status, Signer, Timestamp}]."""
    if not files:
        return []
    with tempfile.TemporaryDirectory() as tmp:
        listing = Path(tmp) / "files.txt"
        listing.write_text("\n".join(str(f) for f in files), encoding="utf-8")
        script = (
            "$ErrorActionPreference='Stop';"
            f"$p=Get-Content -LiteralPath '{listing}' -Encoding UTF8;"
            "$r=@(Get-AuthenticodeSignature -LiteralPath $p | ForEach-Object { [pscustomobject]@{"
            "Path=$_.Path;Status=[string]$_.Status;"
            "Signer=if($_.SignerCertificate){$_.SignerCertificate.Subject}else{''};"
            "Timestamp=if($_.TimeStamperCertificate){$_.TimeStamperCertificate.Subject}else{''}} });"
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
            "ConvertTo-Json -InputObject $r -Compress"
        )
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise SigningError(f"Get-AuthenticodeSignature falhou: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def verify(files: list[Path], config: SignConfig) -> None:
    """Cada arquivo precisa ter assinatura e carimbo de tempo; status != Valid falha (salvo untrusted)."""
    problems, warnings = [], []
    for item in get_signatures(files):
        name = item["Path"]
        if not item["Signer"]:
            problems.append(f"{name}: sem assinatura")
            continue
        if not item["Timestamp"]:
            problems.append(f"{name}: sem carimbo de tempo")
        if item["Status"] != "Valid":
            (warnings if config.allow_untrusted else problems).append(f"{name}: status {item['Status']}")
    for w in warnings[:5]:
        print(f"AVISO (GEPPETTO_SIGN_ALLOW_UNTRUSTED=1): {w}")
    if len(warnings) > 5:
        print(f"AVISO: ... e mais {len(warnings) - 5} com status diferente de Valid")
    if problems:
        raise SigningError("Verificação da assinatura falhou:\n  " + "\n  ".join(problems))


def sign_paths(paths: list[Path], config: SignConfig) -> list[Path]:
    """Assina arquivos dados (como estão) e PEs sem assinatura sob as pastas; verifica ao final."""
    files: list[Path] = []
    for p in paths:
        if p.is_dir():
            files += select_targets(p)
        elif p.is_file():
            files.append(p)
        else:
            raise SigningError(f"Arquivo não encontrado: {p}")
    if not files:
        print("Nada a assinar.")
        return []
    print(f"Assinando {len(files)} arquivo(s) [{config.mode}, TSA {config.timestamp_url}]...", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        meta = write_azure_metadata(config, Path(tmp)) if config.mode == "azure" else None
        for i in range(0, len(files), BATCH_SIZE):
            _run_signtool(config, [str(f) for f in files[i:i + BATCH_SIZE]], meta)
    verify(files, config)
    print(f"{len(files)} arquivo(s) assinados e verificados.")
    return files


def status(target: Path) -> int:
    files = [target] if target.is_file() else sorted(p for p in target.rglob("*") if is_pe(p))
    rows = get_signatures(files)
    unsigned = sum(1 for r in rows if not r["Signer"])
    for r in rows:
        print(f"{r['Status']:<14} {'ts' if r['Timestamp'] else '--'} {r['Signer'] or '(sem assinatura)':<50} {r['Path']}")
    print(f"\n{len(rows)} PE(s); {len(rows) - unsigned} assinados, {unsigned} sem assinatura.")
    return 0


def main(argv: "list[str] | None" = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 2 or argv[0] not in ("sign", "status"):
        print(__doc__)
        return 2
    try:
        if argv[0] == "status":
            return status(Path(argv[1]))
        config = load_config()
        if config is None:
            print("AVISO: GEPPETTO_SIGN_MODE não definido; nada foi assinado.")
            return 0
        sign_paths([Path(a) for a in argv[1:]], config)
        return 0
    except SigningError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
