---
name: geppetto-dev
description: Ciclo de desenvolvimento do Geppetto Desktop e CLI. Use para rodar o app pelo código-fonte, executar testes e linters via RTK, compilar a interface, empacotar e gerenciar estado, logs e versões.
---

# Ciclo de Desenvolvimento do Geppetto

Guia prático para desenvolvimento, teste, compilação e empacotamento do Geppetto Desktop (`Geppetto.app` no macOS / `Geppetto.exe` no Windows) e do CLI.

## 1. Ambiente e Pré-requisitos

- **Python**: 3.12+ para desenvolvimento; **3.14** para gerar o pacote e instalador oficial (`.python-version`).
- **Node.js**: 20.19+ ou 22.12+ (para a interface em `ui/`).
- **Sistemas operacionais suportados**:
  - **macOS**: macOS 12+ (Apple Silicon arm64 ou Intel x86_64). Utiliza PTY POSIX via `ptyprocess` e WKWebView.
  - **Windows**: Windows 10/11 com WebView2 Runtime instalado (padrão no Windows 11) e ConPTY.
- **RTK (Rust Token Killer)**: v0.43+ instalado (`~/.local/bin/rtk`). No Antigravity, no macOS e no Windows, **sempre prefixe os comandos com `rtk`** explicitamente para economizar tokens.

### Preparação do ambiente

**No macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cd ui && npm install && npm run build && cd ..
```
*(Ou execute `./packaging/install-macos.sh` para compilação e instalação direta no sistema).*

**No Windows:**
```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt

cd ui
npm install
npm run build
cd ..
```

## 2. Executando o App pelo Código-Fonte

### Modo A: Desktop Padrão (com UI estática compilada)
Na raiz do repositório, com o ambiente virtual ativo:
```bash
# macOS/Linux:
.venv/bin/python -m geppetto_app

# Windows:
python -m geppetto_app
```

### Modo B: Desenvolvimento da Interface (Hot Reload com Vite)
Abra dois terminais:
1. **Terminal 1 (Vite Dev Server)**:
   ```bash
   cd ui
   npm run dev
   # Vite escuta em http://localhost:5173
   ```
2. **Terminal 2 (App apontando para o Vite)**:
   ```bash
   # macOS/Linux:
   .venv/bin/python -m geppetto_app --ui-url http://localhost:5173

   # Windows:
   python -m geppetto_app --ui-url http://localhost:5173
   ```

### Parâmetros úteis de execução
- `--debug`: Abre a janela pywebview com DevTools (F12 / Inspecionar Elemento) habilitado para depuração da interface.
- `--headless`: Inicia apenas o backend FastAPI/uvicorn local, sem abrir a janela gráfica.

## 3. Testes Automatizados (Obrigatório via RTK)

A suíte possui mais de 132 testes e inclui testes ponta a ponta com ConPTY/PTY real e CLI simulado (`fake_claude.py`).

> [!IMPORTANT]
> **Nunca execute `pytest` puro.** Sempre utilize `rtk test`:
> ```bash
> # macOS:
> rtk test .venv/bin/python -m pytest tests/
>
> # Windows:
> rtk test pytest tests/
> ```

### Comandos de teste mais frequentes
- **Suíte inteira resumida**:
  ```bash
  rtk test .venv/bin/python -m pytest tests/
  ```
- **Apenas app desktop**:
  ```bash
  rtk test .venv/bin/python -m pytest tests/test_desktop_app.py
  ```
- **Testes de catálogo e escolha de agentes**:
  ```bash
  rtk test .venv/bin/python -m pytest tests/test_executor_choice.py
  ```
- **Filtro por nome de teste**:
  ```bash
  rtk test .venv/bin/python -m pytest tests/ -k "end_to_end or hooks_answer"
  ```
- **Saída crua com tracking (se precisar depurar falhas detalhadas)**:
  ```bash
  rtk proxy .venv/bin/python -m pytest tests/ -k "nome_do_teste" -vv
  ```

## 4. Linting e Formatação

- **Checagem estática (Ruff)**:
  ```bash
  # Se rtk ruff não encontrar ruff no PATH global (comum no macOS):
  .venv/bin/python -m ruff check geppetto_app tests
  # Ou se disponível globalmente:
  rtk ruff check geppetto_app tests
  ```
- **Formatação**:
  ```bash
  .venv/bin/python -m ruff format geppetto_app tests
  ```

## 5. Compilação da UI e Empacotamento

### Compilação da interface
```bash
cd ui
npm run lint    # oxlint
npm run build   # tsc -b && vite build -> ui/dist
cd ..
```

### Build Local Pós-Demanda (sem `--installer`)

Toda demanda que altere `geppetto_app/`, `core/`, `ui/` ou `packaging/` **termina**, após a `geppetto-suite-verde`, gerando o build local executável para o usuário testar imediatamente (skill `geppetto-build-local`, agente `geppetto-packager`):
- **macOS:** `.venv/bin/python packaging/build.py` → gera, valida e assina ad-hoc `dist/Geppetto.app` (+ `dist/SHA256SUMS-macos.txt`). Se a sessão roda dentro do `/Applications/Geppetto.app` aberto, **não** sobrescreva `/Applications/Geppetto.app` a quente: entregue `dist/Geppetto.app` e informe o comando de cópia/abertura.
- **Windows:** `python packaging/build.py` (ou `.venv\Scripts\python packaging/build.py`) → `dist/Geppetto/Geppetto.exe` + `geppetto-helper.exe` (+ `dist/SHA256SUMS.txt`).
- No modo Orquestrador, esse é o **último nó do DAG** de `spawn_agents`, delegado a um agente.
- Exceção: perguntas conversacionais ou edições exclusivas de `.md` não exigem recompilar, salvo pedido do usuário.

### Release com `--installer` (somente "subir na main")

O instalador (`.dmg` / Setup `.exe`) é gerado apenas no fluxo de release (Seção 8 e `docs/RELEASE.md`); não o gere em demandas comuns.

### Empacotamento Desktop e Instaladores
- **No macOS (`.dmg`)**:
  ```bash
  .venv/bin/python packaging/build.py --installer
  # Gera dist/Geppetto-<versão>-macos-<arch>.dmg
  ```
- **No Windows (`.exe` e instalador Setup)**:
  ```powershell
  python packaging/build.py --installer
  # Requer Inno Setup 6 instalado. Gera dist\Geppetto-Setup-<versão>.exe
  ```
  *(Feche instâncias de `Geppetto.exe` antes de rodar o build no Windows).*

### Recompilar bootloader do PyInstaller (para evitar falso-positivo em EDR)
```bash
python packaging/build_bootloader.py
```

## 6. Onde Ficam Logs e Estado

Todos os dados locais do aplicativo residem em `~/.geppetto/` (macOS/Linux) ou `%USERPROFILE%\.geppetto\` (Windows):

| Arquivo / Diretório | Função |
|---|---|
| `app.json` | Configurações persistidas (IAs instaladas, papéis de orquestrador/agente, `auto_mode`, `close_completed_clis`, `permission_mode`, `idle_seconds`). |
| `workspaces.json` | Registro de workspaces (sessões) e agentes para retomada (`--resume`) e histórico. |
| `usage-ledger.json` | Custo acumulado diário das sessões. |
| `history.sqlite` | Histórico de tarefas, tempos, tokens e taxas de sucesso de cada agente. |
| `app.log` | Arquivo de log geral do backend do app. |
| `runtime.json` | Porta e token de autenticação temporários da instância em execução. |
| `sessions/<agente>/` | Arquivos da sessão: `settings.json`, `mcp.json`, `role.md` e `task.md`. |

Para redefinir o app para o estado inicial de fábrica, basta fechar o app e remover `~/.geppetto/app.json`.

## 7. Convenção de Versão

A versão do projeto vive sincronizada em **4 pontos obrigatórios**:
1. `geppetto_app/__init__.py`: `__version__ = "0.10.0"` (lido pelo PyInstaller, pelo Inno Setup e pelo `build.py`).
2. `geppetto_app/helper.py`: `SERVER_VERSION = "0.10.0"` (versão exposta pelo servidor MCP stdio).
3. `ui/package.json`: `"version": "0.10.0"` (versão do frontend da interface).
4. `.claude/skills/geppetto-dev/SKILL.md`: nesta própria Seção 7.

Além dos 4 arquivos de código e documentação acima, cada release requer a criação do respectivo arquivo de notas em `docs/releases/vX.Y.Z.md` (ex.: `docs/releases/v0.8.4.md`).

Para betas ("subir na beta") a versão completa é `X.Y.Z-beta.N` (X.Y.Z = próxima estável) nos mesmos 4 pontos, com notas `docs/releases/vX.Y.Z-beta.N.md`, publicadas só no repositório privado; ver `.agents/AGENTS.md` regra 7 e `docs/RELEASE.md`.

Ao alterar a versão:
1. Atualize simultaneamente os 4 pontos acima.
2. O teste de empacotamento e inicialização valida essa consistência.
3. Consulte `docs/RELEASE.md` para o procedimento completo de publicação de release.

## 8. Subir na main = publicar release

> "Subir na beta" (prerelease `X.Y.Z-beta.N` só no privado, sem tocar a `main`) tem fluxo próprio em `docs/RELEASE.md` ("Versões beta / subir na beta").

**Gatilho:** quando o dono do projeto pedir para "subir na main", o fluxo é o release completo, não só um `git push`. Detalhes e comandos exatos em `docs/RELEASE.md`; o agente `geppetto-release` executa o checklist.

1. Testes (`rtk test .venv/bin/python -m pytest tests/`) e build da UI (`npm run lint && npm run build` em `ui/`) ok.
2. Bump de versão (patch para correções, minor para recursos) nos 4 pontos obrigatórios + patch notes em `docs/releases/vX.Y.Z.md`.
3. **Sempre** rode `graphify update .` (ou `rtk proxy graphify update .`) — obrigatório e incondicional em todo deploy/release, antes do `git add`/`git commit`.
4. Commit `chore: release vX.Y.Z` → `git push origin main`.
5. Gerar o instalador da plataforma atual (`.venv/bin/python packaging/build.py --installer`) e o SHA256 (`shasum -a 256` dentro de `dist/` → `SHA256SUMS-macos.txt`; no Windows, `SHA256SUMS.txt`).
6. `git tag vX.Y.Z` + `git push origin vX.Y.Z` → `gh release create vX.Y.Z --title "Geppetto vX.Y.Z" --notes-file docs/releases/vX.Y.Z.md <instalador> <sha256>` (release existente: `gh release upload ... --clobber`) e o equivalente com `--repo Lens-Tech-BR/geppetto-releases` (ver `docs/RELEASE.md`).
7. Se feito localmente, avisar que o instalador da outra plataforma precisa ser gerado na outra máquina (ou deixar o CI concluir).
8. Fechar com o texto de anúncio para WhatsApp em bloco de código (só "subir na main"; link de download sempre `https://geppetto.lenstech.com.br/download`, nunca o GitHub; ver `docs/RELEASE.md`, passo 10).

> [!NOTE]
> O workflow unificado `.github/workflows/release.yml` roda no push de tags `v*` (ou `workflow_dispatch`): gera os instaladores macOS/Windows e publica também no repositório público `Lens-Tech-BR/geppetto-releases`. Os comandos locais de `gh` acima são o fallback quando o CI estiver indisponível.

## 9. Grafo de Arquitetura (`graphify-out/`)

O diretório `graphify-out/` contém a inteligência estrutural do repositório (mapa de dependências, nós e conexões do código) gerada pelo `graphify`:
- **Intencionalmente versionado no git (fora do `.gitignore`)**: para que qualquer desenvolvedor ou agente em qualquer máquina tenha acesso imediato ao grafo após `git pull`.
- **Manutenção**: execute `graphify update .` ao validar mudanças estruturais em módulos backend ou componentes da interface e, **sempre**, em todo deploy/release.
- **Graphify-First**: consulte `rtk proxy graphify query "<termo>"` antes de varrer arquivos (veja `geppetto-mapa-de-impacto`).
