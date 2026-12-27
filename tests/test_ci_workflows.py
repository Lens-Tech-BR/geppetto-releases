"""Testes estáticos de segurança e conformidade para GitHub Actions, Dependabot e .gitignore."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None


REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
DEPENDABOT_FILE = REPO_ROOT / ".github" / "dependabot.yml"
GITIGNORE_FILE = REPO_ROOT / ".gitignore"

needs_release_workflow = pytest.mark.skipif(
    not (WORKFLOWS_DIR / "release.yml").is_file(),
    reason="release.yml fica só no repositório privado (export-ignore no pacote público)",
)
needs_dependabot = pytest.mark.skipif(
    not DEPENDABOT_FILE.is_file(),
    reason="dependabot.yml fica só no repositório privado (export-ignore no pacote público)",
)


def _load_yaml(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if yaml is not None:
        return yaml.safe_load(text) or {}
    raise RuntimeError("PyYAML não disponível para carregar arquivo YAML")


def test_uses_pinned_by_40_hex_sha():
    """Garante que todo 'uses:' de terceiros seja fixado por SHA de 40 hexadecimais."""
    workflow_files = list(WORKFLOWS_DIR.glob("*.yml")) + list(WORKFLOWS_DIR.glob("*.yaml"))
    assert workflow_files, "Nenhum arquivo de workflow encontrado em .github/workflows"

    sha_pattern = re.compile(r"^[a-zA-Z0-9_\-\.\/]+@([0-9a-fA-F]{40})(\s+#.*)?$")
    unpinned: list[str] = []

    for wf in workflow_files:
        lines = wf.read_text(encoding="utf-8").splitlines()
        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if not stripped.startswith("uses:"):
                continue
            raw_action = stripped[len("uses:"):].strip()
            # Ignora actions locais (ex.: ./actions/...)
            if raw_action.startswith("./"):
                continue
            match = sha_pattern.match(raw_action)
            if not match:
                unpinned.append(f"{wf.name}:{idx} -> {raw_action}")

    assert not unpinned, (
        "As seguintes actions não estão fixadas por commit SHA de 40 hex:\n"
        + "\n".join(unpinned)
    )


def test_top_level_permissions_have_no_write():
    """Garante que o bloco 'permissions' do topo não conceda permissões de escrita."""
    workflow_files = list(WORKFLOWS_DIR.glob("*.yml")) + list(WORKFLOWS_DIR.glob("*.yaml"))
    assert workflow_files

    for wf in workflow_files:
        data = _load_yaml(wf)
        top_perms = data.get("permissions")
        assert top_perms is not None, f"Workflow {wf.name} deve declarar 'permissions' no topo"

        if isinstance(top_perms, str):
            assert "write" not in top_perms.lower(), (
                f"Workflow {wf.name} possui permissão ampla de escrita no topo: {top_perms}"
            )
        elif isinstance(top_perms, dict):
            for perm, val in top_perms.items():
                assert str(val).lower() != "write", (
                    f"Workflow {wf.name} possui permissão de escrita no topo: {perm}: {val}"
                )


def test_id_token_write_only_in_windows_job():
    """Garante que 'id-token: write' seja restrito exclusivamente ao job 'windows' do release.yml."""
    workflow_files = list(WORKFLOWS_DIR.glob("*.yml")) + list(WORKFLOWS_DIR.glob("*.yaml"))
    assert workflow_files

    for wf in workflow_files:
        data = _load_yaml(wf)
        jobs = data.get("jobs", {})
        for job_name, job_data in jobs.items():
            perms = job_data.get("permissions")
            if not perms or not isinstance(perms, dict):
                continue
            id_token_val = str(perms.get("id-token", "")).lower()
            if id_token_val == "write":
                assert wf.name == "release.yml" and job_name == "windows", (
                    f"Permissão 'id-token: write' encontrada indevidamente em {wf.name} no job '{job_name}'"
                )


def test_ci_workflow_exists_and_runs_on_pull_request():
    """Garante que o ci.yml existe e é disparado em eventos de pull_request."""
    ci_file = WORKFLOWS_DIR / "ci.yml"
    assert ci_file.exists(), f"Arquivo não encontrado: {ci_file}"

    data = _load_yaml(ci_file)
    on_trigger = data.get("on") or data.get(True)  # True quando lido sem aspas no YAML
    assert on_trigger is not None, "ci.yml deve conter gatilhos 'on'"

    if isinstance(on_trigger, list):
        triggers = on_trigger
    elif isinstance(on_trigger, dict):
        triggers = list(on_trigger.keys())
    else:
        triggers = [str(on_trigger)]

    assert "pull_request" in triggers, (
        f"ci.yml deve rodar em pull_request. Gatilhos atuais: {triggers}"
    )


@needs_dependabot
def test_dependabot_covers_all_three_ecosystems():
    """Garante que o dependabot.yml cobre os 3 ecossistemas exigidos semanalmente."""
    assert DEPENDABOT_FILE.exists(), f"Arquivo não encontrado: {DEPENDABOT_FILE}"

    data = _load_yaml(DEPENDABOT_FILE)
    updates = data.get("updates", [])
    assert updates, "dependabot.yml não possui seções em 'updates'"

    ecosystems = {}
    for entry in updates:
        eco = entry.get("package-ecosystem")
        dir_path = entry.get("directory")
        interval = (entry.get("schedule") or {}).get("interval")
        ecosystems[eco] = {"directory": dir_path, "interval": interval}

    expected = {
        "pip": "/",
        "npm": "/ui",
        "github-actions": "/",
    }

    for eco, expected_dir in expected.items():
        assert eco in ecosystems, f"Ecossistema '{eco}' ausente no dependabot.yml"
        assert ecosystems[eco]["directory"] == expected_dir, (
            f"Diretório incorreto para ecossistema '{eco}': esperado {expected_dir}, obtido {ecosystems[eco]['directory']}"
        )
        assert ecosystems[eco]["interval"] == "weekly", (
            f"Intervalo incorreto para '{eco}': esperado 'weekly', obtido {ecosystems[eco]['interval']}"
        )


def test_gitignore_covers_env_and_keys():
    """Garante que o .gitignore cubra arquivos .env e arquivos de chaves privadas/certificados."""
    assert GITIGNORE_FILE.exists(), f"Arquivo não encontrado: {GITIGNORE_FILE}"

    lines = [line.strip() for line in GITIGNORE_FILE.read_text(encoding="utf-8").splitlines()]
    required_entries = {".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx"}

    for entry in required_entries:
        assert entry in lines, f"Entrada obrigatória '{entry}' não encontrada no .gitignore"


def _release_text() -> str:
    return (WORKFLOWS_DIR / "release.yml").read_text(encoding="utf-8")


def test_release_guard_script_exists_and_is_stdlib_only():
    script = REPO_ROOT / "packaging" / "release_guard.py"
    assert script.is_file()
    assert "requests" not in script.read_text(encoding="utf-8")


@needs_release_workflow
def test_public_job_uses_guard_and_never_clobbers():
    data = _load_yaml(WORKFLOWS_DIR / "release.yml")
    steps = data["jobs"]["public"]["steps"]
    body = "\n".join(str(s.get("run", "")) for s in steps)
    assert "packaging/release_guard.py" in body
    assert "--clobber" not in body
    assert any("checkout" in str(s.get("uses", "")) for s in steps), "public precisa do checkout para o guard"


@needs_release_workflow
def test_private_upload_jobs_use_guard_and_never_clobber():
    data = _load_yaml(WORKFLOWS_DIR / "release.yml")
    for job in ("macos", "windows"):
        body = "\n".join(str(s.get("run", "")) for s in data["jobs"][job]["steps"])
        assert "release_guard.py" in body, job
        assert "--clobber" not in body, job
    assert "--clobber" not in _release_text()


@needs_release_workflow
def test_prerelease_only_in_private_repo_and_public_job_skips_betas():
    data = _load_yaml(WORKFLOWS_DIR / "release.yml")
    private = "\n".join(str(s.get("run", "")) for s in data["jobs"]["release"]["steps"])
    assert "*-*)" in private and "--prerelease" in private
    public_job = data["jobs"]["public"]
    # betas nunca vão para o repositório público
    assert "contains(inputs.tag || github.ref_name, '-')" in str(public_job["if"])
    assert str(public_job["if"]).strip().startswith("${{ !contains(")
    public = "\n".join(str(s.get("run", "")) for s in public_job["steps"])
    assert "--prerelease" not in public and "CHANNEL_FLAGS" not in public
    assert "--latest" in public
    # checagem defensiva antes de qualquer acesso ao repositório público
    assert "*-*)" in public and "exit 1" in public
    assert public.index("*-*)") < public.index("gh release view")


@needs_release_workflow
def test_prerelease_artifact_globs_match_beta_names():
    import fnmatch
    for name, pattern in (
        ("Geppetto-0.9.7-beta.1-macos-arm64.dmg", "*.dmg"),
        ("Geppetto-Setup-0.9.7-beta.1.exe", "Geppetto-Setup-*.exe"),
    ):
        assert fnmatch.fnmatch(name, pattern)
    text = _release_text()
    assert "dist/*.dmg" in text and r"dist\Geppetto-Setup-*.exe" in text


@needs_release_workflow
def test_checksums_only_list_installer_with_installer_flag():
    """O build.py --installer escreve o SHA256SUMS só com o instalador; o release.yml não o reescreve."""
    assert "shasum -a 256" not in _release_text()


@needs_release_workflow
def test_release_verify_checks_tag_matches_app_version():
    text = (WORKFLOWS_DIR / "release.yml").read_text(encoding="utf-8")
    assert "Conferir tag x versão do app" in text and '"$TAG" != "v$VERSION"' in text


@needs_release_workflow
def test_release_uses_no_artifacts_and_public_verifies_sha256():
    text = _release_text()
    assert "upload-artifact" not in text
    assert "download-artifact" not in text
    data = _load_yaml(WORKFLOWS_DIR / "release.yml")
    public_steps = data["jobs"]["public"]["steps"]
    public_runs = "\n".join(str(s.get("run", "")) for s in public_steps)
    assert "gh release download" in public_runs
    assert "for sums in SHA256SUMS-macos.txt SHA256SUMS.txt" in public_runs
    assert "sha256sum -c -" in public_runs
