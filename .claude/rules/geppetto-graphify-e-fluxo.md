# Graphify-First, Build Local e Fluxo de Entrega

- **Graphify-First (PROIBIDO varrer arquivos às cegas)**:
  - Antes de explorar módulos, funções, rotas ou dependências, **SEMPRE** consulte `rtk proxy graphify query "<simbolo_ou_caminho::simbolo>"`.
  - **Nunca** inicie investigações varrendo pastas com `grep`, `rg`, `find` ou `ls` recursivos nem lendo arquivos inteiros à procura de definições.
  - Use `caminho/arquivo.py::simbolo` para desambiguar nós homônimos, `--budget <N>` quando a saída for truncada e leia apenas as linhas indicadas por `loc=L...`.

- **Build Local Obrigatório ao Terminar Demandas**:
  - Toda demanda que altere código do aplicativo (`geppetto_app/`, `core/`, `ui/`, `packaging/`) **DEVE**, após passar na `geppetto-suite-verde`, gerar o build local executável via `.venv/bin/python packaging/build.py` (macOS → `dist/Geppetto.app`; Windows → `dist/Geppetto/Geppetto.exe`), seguindo a skill `geppetto-build-local`.
  - Em modo Orquestrador, **nunca** execute `build.py` diretamente: delegue a etapa final de build local via `spawn_agents` (preferencialmente ao subagente `geppetto-packager`), entregando o binário pronto para teste do usuário.

- **`graphify update .` Obrigatório em Mudanças Estruturais e em TODO Deploy/Release**:
  - Sempre atualize `graphify-out/` com `graphify update .` ao criar, alterar ou remover módulos ou símbolos relevantes.
  - Execute `graphify update .` **incondicionalmente em todo deploy/release** antes do commit final.
