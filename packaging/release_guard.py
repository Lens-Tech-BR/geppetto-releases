"""Trava contra republicar uma versão com binários diferentes (usada pelo release.yml).

Recebe os assets que o release da tag já tem (JSON de `gh release view <tag> --json assets`, onde cada
asset traz `name` e `digest` = "sha256:<hex>") e os arquivos locais a publicar. Para cada arquivo:

- não existe no release        -> entra na lista de envio (stdout, um caminho por linha);
- existe com o MESMO digest    -> pulado (reexecução idempotente);
- existe com digest DIFERENTE  -> falha (exit 1): os usuários e a API já têm o SHA-256 antigo.

Sem release (primeira publicação), passe `--no-release`: todos os arquivos vão para a lista de envio.
Saída: stdout = arquivos a enviar; stderr = mensagens. Exit 0 ok; 1 digest diferente; 2 erro de uso/arquivo.
Python puro (stdlib), sem rede: quem consulta o GitHub é o YAML.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path


class GuardError(Exception):
    """Erro de uso (arquivo local ausente, JSON inválido). Exit 2."""


class DigestMismatch(Exception):
    """Release já publicado com outro binário. Exit 1."""


@dataclass
class Plan:
    upload: list[Path] = field(default_factory=list)
    skip: list[Path] = field(default_factory=list)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_assets(data) -> dict[str, str | None]:
    """Aceita {"assets": [...]} (saída do gh) ou a lista direta. Devolve nome -> sha256 hex (ou None)."""
    items = data.get("assets", []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise GuardError("JSON de assets inválido: esperado lista ou objeto com a chave 'assets'.")
    out: dict[str, str | None] = {}
    for item in items:
        name = item.get("name")
        digest = item.get("digest")
        if not name:
            continue
        out[name] = digest.split(":", 1)[1].lower() if isinstance(digest, str) and ":" in digest else None
    return out


def make_plan(remote: dict[str, str | None], files: list[Path], tag: str = "a tag") -> Plan:
    plan = Plan()
    for path in files:
        path = Path(path)
        if not path.is_file():
            raise GuardError(f"Arquivo a publicar não encontrado: {path}. O build não gerou o que o release espera.")
        name = path.name
        if name not in remote:
            plan.upload.append(path)
            continue
        remote_digest = remote[name]
        if remote_digest is None:
            raise DigestMismatch(
                f"{tag}: o asset {name} já existe no release mas sem digest SHA-256 para conferir. "
                "Não republique: suba uma nova versão (ver 'Hotfix e republicação' em docs/RELEASE.md)."
            )
        if sha256_file(path) == remote_digest:
            plan.skip.append(path)
        else:
            raise DigestMismatch(
                f"{tag} já foi publicada com outros binários ({name} tem SHA-256 diferente do já publicado); "
                "os usuários e a API já têm o SHA-256 antigo. Não republique: suba uma nova versão "
                "(ver 'Hotfix e republicação' em docs/RELEASE.md)."
            )
    return plan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tag", default="a tag", help="tag do release (só para as mensagens)")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--assets", type=Path, help="JSON de `gh release view --json assets`")
    group.add_argument("--no-release", action="store_true", help="o release ainda não existe")
    parser.add_argument("files", nargs="+", type=Path, help="arquivos locais a publicar")
    args = parser.parse_args(argv)

    try:
        if args.no_release:
            remote: dict[str, str | None] = {}
        else:
            try:
                remote = parse_assets(json.loads(args.assets.read_text(encoding="utf-8-sig")))
            except (OSError, ValueError) as exc:
                raise GuardError(f"Não foi possível ler {args.assets}: {exc}") from exc
        plan = make_plan(remote, args.files, args.tag)
    except DigestMismatch as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1
    except GuardError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2

    for path in plan.skip:
        print(f"= {path.name}: já publicado com o mesmo SHA-256, pulando.", file=sys.stderr)
    for path in plan.upload:
        print(path.as_posix() if sys.platform != "win32" else str(path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
