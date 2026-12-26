---
# Regra global de versionamento e publicação
---

# Versão e Publicação de Release

- **Gatilho "subir na main"**: significa publicar release completo com tag, patch notes e instalador anexado via `gh` (conforme `docs/RELEASE.md` e agente `geppetto-release`). Nunca faça apenas `git push` na `main`. O gatilho termina com o texto de anúncio para WhatsApp em bloco de código (`docs/RELEASE.md`, passo 10; link de download sempre `https://geppetto.lenstech.com.br/download`, nunca o GitHub); nunca na beta.
- **Gatilho "subir na beta"**: publica versão de teste `X.Y.Z-beta.N` (X.Y.Z = próxima estável; N sobe a cada beta) com tag no commit testado, push da tag e da branch, **sem** merge/push na `main` e sem "latest" e **só no repositório privado** (`Lens-Tech-BR/geppetto-app`; o job `public` pula tags com `-`); correção = `-beta.N+1`; aprovada, "subir na main" publica `X.Y.Z` com build novo (nunca promove binário de beta). Texto completo: `.agents/AGENTS.md` regra 7 e `docs/RELEASE.md` ("Versões beta / subir na beta"). Instalação: `gh release download vX.Y.Z-beta.N --repo Lens-Tech-BR/geppetto-app` (exige acesso ao privado); betas não chegam pela API nem pelo update in-app, de propósito.
- **Código público**: `Lens-Tech-BR/geppetto-releases` guarda releases e o código-fonte (sem o histórico do privado). Só no "subir na main", antes da tag: `git archive` por cima da `main` pública, commit e push **sem force** (`docs/RELEASE.md`, "Publicar o código-fonte"). Documento ou arquivo interno novo entra em `.gitattributes` com `export-ignore`; beta nunca publica fonte.
- **4 pontos obrigatórios de versão (sincronia estrita)**:
  1. `geppetto_app/__init__.py`: `__version__ = "X.Y.Z"`
  2. `geppetto_app/helper.py`: `SERVER_VERSION = "X.Y.Z"`
  3. `ui/package.json`: `"version": "X.Y.Z"`
  4. `.claude/skills/geppetto-dev/SKILL.md`: Seção 7 ("Convenção de Versão")
- **Notas de Release**: crie `docs/releases/vX.Y.Z.md` com aviso de Gatekeeper e resumo em português. Nunca edite notas de versões anteriores.
- **Instaladores e CI**:
  - O workflow unificado `.github/workflows/release.yml` (acionado por push de tag `v*` ou `workflow_dispatch`) gera os instaladores macOS/Windows e publica no release privado e no repositório público `Lens-Tech-BR/geppetto-releases` (de onde usuários e a API de updates baixam). Detalhes em `docs/RELEASE.md`.
  - Fallback local (CI indisponível): `.venv/bin/python packaging/build.py --installer`, SHA256 em `dist/` e `gh release create/upload` **nos dois repositórios** (privado e `--repo Lens-Tech-BR/geppetto-releases`), conforme `docs/RELEASE.md`.
  - Lembrar que a máquina atual gera apenas o instalador de seu OS; avisar sobre a outra plataforma.
- **Grafo de Arquitetura**: `graphify-out/` é versionado fora do `.gitignore`. Em **todo deploy/release**, `graphify update .` (ou `rtk proxy graphify update .`) é **obrigatório e incondicional** antes do `git add`/`git commit` de release — sem exceção por "mudança estrutural".
- **Integridade do Git**: nunca utilize `git push --force` e nunca reescreva tags existentes.
- **Versão publicada é imutável**: nunca use `--clobber`, apague assets nem contorne `packaging/release_guard.py` para "corrigir" uma tag já publicada; suba uma nova versão (`X.Y.Z+1` ou `-beta.N+1`). Reexecutar só `public` (ou um envio com os mesmos artefatos) é seguro: digest igual é pulado e arquivo faltante é enviado. Reexecutar `macos`/`windows` recompila e muda o SHA-256; só é seguro se o job falhou antes de enviar qualquer arquivo.
- **Beta**: tag `vX.Y.Z-beta.N` (igual a `v` + `__version__`, conferido pelo job `verify`) vira prerelease (`--prerelease --latest=false`) **somente no repositório privado**; o job `public` não roda para tags com `-` e aborta se rodar. No macOS a versão completa fica em `GeppettoVersion` no `Info.plist`; as chaves `CFBundle*Version` são só `x.y.z` (`metadata.numeric_version`).
- **SHA256SUMS**: com `--installer`, `SHA256SUMS-macos.txt`/`SHA256SUMS.txt` listam apenas o instalador; publique-os como gerados.
- **Defesa no app**: o canal `stable` ignora versão com sufixo prerelease, mesmo assinada (`geppetto_app/update.py`).
- **Requisitos da `geppetto-api` (estáveis)**: `download_url` direto para o `.dmg`/`.exe`; `sha256` do próprio arquivo (de preferência do `digest` do asset do GitHub); eco do `channel` no envelope `GEPR1`. Nota de futuro, só se um dia as betas forem públicas: canal `beta` na API (ver `docs/RELEASE.md`).
