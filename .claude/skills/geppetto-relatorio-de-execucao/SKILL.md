---
name: geppetto-relatorio-de-execucao
description: Padrão para emissão de relatório de execução e encerramento de tarefas no Geppetto. Garante rastreabilidade com arquivo:linha, contagens reais de testes e atualização documental.
---

# Relatório de Execução e Fechamento de Tarefas

Todo agente ou desenvolvedor que conclui uma tarefa no Geppetto deve emitir um relatório final estruturado segundo este padrão antes de devolver o controle ao orquestrador ou ao usuário.

## Checklist Obrigatório do Relatório

Ao concluir uma entrega, seu resumo deve conter:

### 1. Resumo Executivo
- Descrição sucinta do que foi solicitado e o que foi efetivamente implementado.

### 2. Arquivos Criados ou Alterados
- Lista completa e exata dos caminhos modificados.
- Sempre que cabível, cite referências pontuais no formato `caminho/do/arquivo:linha` para facilitar a auditoria do revisor ou orquestrador.

### 3. Decisões Técnicas e Arquiteturais
- Principais escolhas de implementação e aderência às regras do projeto (sem dependências externas pesadas, processos via `proc.py`, sessões sem estado, limite de caracteres de prompts).

### 4. Evidências de Validação (Comandos e Contagens Reais)
- Registre os comandos executados via RTK e seus resultados literais:
  - **Pytest**: contagem exata de testes que passaram (ex.: `XX passed in Y.YYs`).
  - **Ruff**: confirmação de integridade estática (`0 errors`).
  - **Node Tests (Office)**: resultado exato dos testes de escritório (ex.: `pass 34, fail 0`).
  - **Vite / TypeScript**: confirmação de build e ausência de erros de tipagem.
- *Atenção*: nunca omita falhas ou presuma que os testes passaram sem executá-los.

### 5. Build Local Gerado (obrigatório em demanda de código)
- Informe o caminho do executável gerado em `dist/` (`dist/Geppetto.app` no macOS ou `dist/Geppetto/Geppetto.exe` no Windows) e a confirmação de validação do bundle pelo `packaging/build.py` (skill `geppetto-build-local`).
- Se a sessão roda dentro do `/Applications/Geppetto.app` aberto, registre que ele não foi sobrescrito e informe o comando de cópia/abertura.
- Dispensado apenas em perguntas conversacionais ou edições exclusivas de `.md`; nesse caso, declare "build não aplicável".

### 6. Pendências ou Bloqueios
- Liste se alguma ação foi negada por permissões do ambiente, se algo ficou fora do escopo ou se passos subsequentes são necessários (ex.: compilação do instalador na plataforma complementar).

### 7. Atualização de Documentação e Grafo de Arquitetura
- **`docs/6-progresso.md`**: atualizar sempre que a entrega concluir um marco funcional ou arquitetural importante.
- **`graphify update .`**: rodar obrigatoriamente se novos arquivos, módulos ou dependências estruturais foram criados ou removidos — e **sempre** em deploy/release.
