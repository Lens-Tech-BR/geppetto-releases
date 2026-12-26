---
name: geppetto-mapa-de-impacto
description: Guia de início de demanda e mapeamento de impacto via grafo de arquitetura (graphify). Use para checar a frescura do grafo, mapear dependências e estimar se a tarefa é simples ou multi-frente.
---

# Mapa de Impacto de Demanda

Procedimento obrigatório no início de qualquer nova demanda ou investigação no Geppetto.

## 1. Checar Frescura do Grafo de Arquitetura

O repositório mantém o grafo de nós e dependências em `graphify-out/` (versionado no git). Antes de iniciar o planejamento:

1. Obtenha o commit atual:
   ```bash
   git rev-parse --short HEAD
   ```
2. Inspecione o cabeçalho de `graphify-out/GRAPH_REPORT.md` (na seção `## Graph Freshness`):
   ```bash
   rtk read graphify-out/GRAPH_REPORT.md | head -n 25
   ```
3. Se o hash do commit diferir ou o grafo estiver ausente/desatualizado, atualize-o imediatamente:
   ```bash
   graphify update .
   ```

## 2. Consultar Impacto no Grafo (Graphify-First)

> [!IMPORTANT]
> **Proibido varrer arquivos às cegas.** Antes de investigar qualquer demanda, bug ou módulo, busque **primeiro** no `graphify` — nunca saia varrendo diretórios e arquivos com `grep`, `rg`, `find`, `ls` ou leituras inteiras.

Utilize o `graphify query` para identificar módulos conectados, chamadores e dependências do conceito ou arquivo a ser alterado:

```bash
rtk proxy graphify query "<nome_do_modulo_ou_termo>"
graphify query "<caminho/arquivo.py::simbolo>"
```
Exemplos:
- `graphify query "proc.py"`
- `graphify query "helper.py"`
- `graphify query "OfficeTheme"`
- `graphify query "LicenseGate"`

O retorno indicará o grau do nó (in/out-degree), nós vizinhos e a comunidade estrutural em que reside.

### Boas práticas do `graphify query`
1. **Ambiguidade** (ex.: `orchestrator` ou `build`): qualifique com `caminho/arquivo.py::simbolo` ou use o `id` completo retornado pelo próprio `graphify query`.
2. **Resposta truncada** pelo orçamento padrão de 2000 tokens: use `--budget <N>` ou consulte o símbolo específico — não recorra a `grep` global.
3. **Leitura cirúrgica:** com o `src=<arquivo>` e `loc=L<linha>` devolvidos pelo grafo, leia apenas o trecho necessário (`rtk read` / intervalo de linhas).
4. **`rtk grep` / `rtk rg`** ficam restritos a strings literais de interface/mensagens que não são nós do grafo, e sempre apontados para o arquivo/pasta já identificado pelo `graphify`.

## 3. Leitura Econômica com RTK

Identificados os arquivos alvos **pelo grafo**, leia apenas os trechos estritamente necessários via RTK:
- Leitura de arquivo/trecho: `rtk read <caminho>` (guiado por `src`/`loc`)
- Strings literais fora do grafo: `rtk grep "<texto>" <arquivo-ou-pasta-já-identificado>`

## 4. Classificação da Demanda

Com base no mapa de impacto, classifique a demanda:

| Tipo | Critérios | Estratégia de Execução |
|---|---|---|
| **Simples / Pontual** | Alteração localizada em 1 módulo, sem impacto em contratos de API/MCP, sem risco concorrente. | Executada por um único agente via `spawn_agents`. |
| **Multi-frente / Estrutural** | Alterações conjuntas (ex.: backend + frontend), alterações no contrato MCP (`helper.py` / `prompts.py`), ou múltiplos arquivos alterados concorrentemente. | O orquestrador decompõe em DAG de subtarefas, disparando agentes via `spawn_agents` com `isolate: true` (worktrees git isolados) e `depends_on` conforme as dependências reais. |

## 5. Mapeamento de Testes

Consulte a skill `geppetto-suite-verde` para selecionar a suíte mínima de testes que deve validar os módulos impactados durante e ao final da implementação.

## 6. Planeje o Fechamento

Se a demanda alterar `geppetto_app/`, `core/`, `ui/` ou `packaging/`, inclua no plano (e, no orquestrador, como **último nó do DAG**) a geração do build local via skill `geppetto-build-local`, após a suíte verde e o `graphify update .`.
