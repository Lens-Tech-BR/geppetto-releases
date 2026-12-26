---
paths:
  - "geppetto_app/telemetry.py"
  - "geppetto_app/agy.py"
  - "geppetto_app/cursor.py"
  - "geppetto_app/codex.py"
  - "geppetto_app/quota.py"
  - "geppetto_app/efficiency.py"
---

# Telemetria, Bancos Locais e Multiplataforma

- **SQLite URI e WAL ativo no Windows/macOS**:
  - **NUNCA** use `f"file:{path.as_posix()}?mode=ro"` (quebra no Windows com letras de drive sem barra tripla e caminhos com espaços); use sempre `f"{path.resolve().as_uri()}?mode=ro"`.
  - Em bancos ativos em modo WAL (`store.db` do Cursor, `state_*.sqlite` do Codex), **NUNCA** caia direto em `?immutable=1` quando houver `.db-wal` com lock no Windows (pois `?immutable=1` ignora o `.db-wal` e perde os turnos em andamento): copie `.db` + `.db-wal` (e `.db-shm` se existir) para um `tempfile.TemporaryDirectory()` e abra a cópia.

- **Normalização de diretórios (`_norm_dir`)**:
  - **SEMPRE** remova prefixos verbatim do Windows (`\\?\UNC\`, `\\?\`, `//?/`, `\??\`) emitidos por CLIs em Rust (como Codex `std::fs::canonicalize`).
  - Trate URIs `file:///C:/...` adequadamente.
  - Resolva caminhos curtos 8.3 (ex.: `C:\Users\GUILHE~1.FFE`) e symlinks (`/var` → `/private/var`) via `os.path.realpath` **somente quando `os.path.exists` for verdadeiro** (para não quebrar caminhos sintéticos em testes unitários).

- **Fallbacks de telemetria de uso e contexto**:
  - `read_usage` deve aceitar `session_id == ""` e retornar o percentual/janela lidos da tela (`parse_screen_usage`) enquanto o `session_id` ainda não foi associado.
  - No Codex (`codex.py`), suporte qualquer arquivo `state_*.sqlite` e varredura direta de `sessions/**/*.jsonl` (`session_meta` + `token_count`).

- **Segurança, isolamento e eficiência**:
  - Nunca logue ou persista tokens de `auth.json` ou Keychain.
  - Respeite as variáveis de ambiente de sobrescrita: `GEPPETTO_AGY_DIR`, `GEPPETTO_CURSOR_DIR`, `GEPPETTO_CURSOR_AUTH_FILE` e `GEPPETTO_CODEX_DIR` / `CODEX_HOME`.
  - Em `efficiency.py`, calcule sugestões estritamente sobre providers com `enabled: True`, ancorando custos aos preços reais.
