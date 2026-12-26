# Relatório de Achados Empíricos

> **Incorporado em `docs/PROJECT.md`** (seção "Achados empíricos do ambiente") durante a
> integração de 2026-09-15. Este arquivo permanece como registro da metodologia e dos dados
> brutos dos experimentos; a conclusão operante e o que foi de fato implementado estão no
> PROJECT.md.

Data dos testes: 15 de setembro de 2026
Ambiente: Windows 11 (AMD64), PowerShell, Git 2.4x com `core.longpaths=true`,
Antigravity CLI (`agy` v1.2.3), Claude Code CLI (`claude` v2.1.260).

---

## 1. Execução do `agy` com CWD arbitrário e Git Worktrees (Risco Aberto nº 2)

### 1.1 Pergunta de pesquisa

> O `agy` aceita executar com `cwd` arbitrário, operando dentro de um Git Worktree separado do
> repositório principal? A flag `--add-dir` é necessária ou altera o comportamento?

### 1.2 Metodologia

Quatro experimentos medidos contra o binário real do `agy`.

#### Teste 1 — diretório temporário isolado (sem repositório Git), `cwd=temp_dir`

```powershell
agy -p "qual o conteudo do arquivo secret_target.txt? responda apenas o conteudo exato" \
    --output-format stream-json --dangerously-skip-permissions
# processo iniciado com cwd=...\Temp\agy_cwd_test_vu0esgi4
```

- O evento `init` reportou corretamente o `cwd`.
- Como o diretório não era repositório Git nem workspace conhecido, o agente buscou o arquivo
  recursivamente no home do usuário (`Desktop`, `Documents`, `Downloads`), estourando
  `context deadline exceeded`.
- **Resultado:** parcialmente ineficaz para diretórios comuns não-Git sem contexto prévio.

#### Teste 2 — diretório temporário isolado com `--add-dir`

```powershell
agy --add-dir "...\Temp\agy_cwd_test_vu0esgi4" -p "..." \
    --output-format stream-json --dangerously-skip-permissions
```

- Registrou o diretório como workspace ativo, invocou `find_by_name` e `view_file` direto no alvo.
- Emitiu `CHAVE_SECRETA_998877`; `status: "SUCCESS"` em **13,1 s**.
- **Resultado:** `--add-dir` força o reconhecimento imediato de qualquer diretório como workspace.

#### Teste 3 — Git Worktree real, `cwd=worktree_dir`, sem `--add-dir`

Repo real, commit inicial, `git worktree add -b track_1 wt_track_1 HEAD`, arquivo
`worktree_file.txt` com `WORKTREE_TOKEN_445566`.

- O `agy` detectou o arquivo-ponteiro `.git` (`gitdir: ...`) e reconheceu o worktree nativamente.
- Emitiu `WORKTREE_TOKEN_445566`; `status: "SUCCESS"`, exit code 0.
- **Resultado: sucesso total.** O `agy` suporta nativamente execução dentro de Git Worktrees
  via `cwd`.

#### Teste 4 — Git Worktree real com `cwd` **e** `--add-dir`

- Respondeu `WORKTREE_TOKEN_445566`, `status: "SUCCESS"` em **12,5 s** (mais rápido pela
  especificação explícita do diretório).

### 1.3 Conclusão e recomendação

- **Veredito: Risco Aberto nº 2 ELIMINADO.**
- **Recomendação:** para tarefas `kind: code`, passar **ambos** — `cwd=worktree_path` no
  subprocesso e `--add-dir <worktree_path>` no comando.

**Status: implementado** em `core/sessions/gemini.py::GeminiSession.execute_stream`.

---

## 2. Caminhos longos (>260 caracteres) no Windows Git

### 2.1 Teste empírico

```python
await create_track(repo_dir, "run_long_path_test_123", "subtrack_" + "a" * 200, base_ref="HEAD")
```

Saída do Git:

```text
Preparing worktree (new branch 'geppetto/run_long_path_test_123/subtrack_aaaa...')
fatal: '$GIT_DIR' too big
Return code: 128
```

### 2.2 Diagnóstico

Mesmo com `core.longpaths=true`, `git worktree add` no Windows tem limite interno em C para os
caminhos calculados em `$GIT_DIR/worktrees/<name>/gitdir`. Quando a composição excede os buffers
internos do Git para branches e worktrees, a criação é recusada.

### 2.3 Mitigação arquitetural

Se `len(track) > 50` ou o caminho projetado ultrapassar ~200 caracteres, usar hash determinístico
curto: `track[:30] + "_" + hashlib.sha256(track.encode()).hexdigest()[:8]`.

**Status: implementado** em `core/scheduler.py::sanitize_track_name`, aplicado no ponto de junção
(onde o Scheduler deriva o nome da trilha) e não dentro de `core/worktree.py` — assim o contrato
de `create_track` continua o mesmo e o teste que verifica o reporte do erro do Git para nomes
longos (`tests/test_worktree.py::test_long_path_handling`) permanece válido.

---

## 3. Shape real do `rate_limit_event` (adicionado em 2026-09-15, run de aceite)

Capturado do `claude` v2.1.260 durante uma run real de 4 tarefas:

```json
{
  "status": "allowed",
  "resetsAt": 1789517400,
  "rateLimitType": "five_hour",
  "overageStatus": "rejected",
  "overageDisabledReason": "org_level_disabled",
  "isUsingOverage": false,
  "unifiedWindows": {
    "five_hour": {"utilization": 0.27, "resetsAt": 1789517400},
    "seven_day": {"utilization": 0.35, "resetsAt": 1789858800}
  }
}
```

Dois achados que mudam a implementação do governor:

1. **A utilização é aninhada**, em `unifiedWindows.<janela>.utilization`, não no topo. Um governor
   que lesse apenas `status` veria `"allowed"` e **aumentaria** a concorrência mesmo com a janela
   prestes a estourar.
2. **Há mais de uma janela simultânea** (5 horas e 7 dias). A mais apertada deve governar.

Atenção a `overageStatus: "rejected"`: é o status do *overage*, não da cota — não deve ser
confundido com o `status` do topo.

**Status: implementado** em `core/governor.py::_extract_utilization`, com o payload literal
preservado como fixture em `tests/test_integration.py::REAL_RATE_LIMIT_INFO`.
