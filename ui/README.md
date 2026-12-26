# Interface do Geppetto Desktop

Frontend (React + TypeScript + xterm.js) da janela do `Geppetto.exe`. Não roda sozinho: o build
(`ui/dist`) é servido pelo backend local do app (`geppetto_app/server.py`) e embutido no executável.

- `src/store.ts`: conexão com o backend (um WebSocket multiplexado) e estado global. A saída dos
  terminais vai direto para o xterm de cada painel, sem passar pelo React.
- `src/components/TerminalView.tsx`: um CLI real (xterm.js ligado ao ConPTY do agente). Ao montar,
  reanexa pelo scrollback do servidor; o `seq` de cada bloco evita duplicar texto entre o replay e a
  saída ao vivo.
- `src/components/WorkspaceView.tsx`: orquestrador à esquerda e subagentes num grid que se
  reorganiza sozinho conforme eles são abertos.
- `src/components/dialogs.tsx`: novo workspace, nova sessão e configurações (IAs, papéis, geral).

## Desenvolvimento

```bash
npm install
npm run dev                                   # Vite em http://localhost:5173
python -m geppetto_app --ui-url http://localhost:5173   # na raiz: janela carregando o Vite
```

`npm run build` antes de empacotar (o `packaging/build.py` já faz isso).

## Identidade visual dos CLIs

O tipo de CLI vem do basename do `command` do provider (fallback pelo `adapter`). Tudo fica em
`src/cli.ts` (`CLI_LOOK`): painel, tema do xterm (cursor, cursorAccent e seleção) e `--cli` no CSS.

| CLI | Glifo | Cor |
|---|---|---|
| Claude Code (`claude`) | ✻ | `#D97757` |
| Antigravity (`agy`) / Gemini CLI (`gemini`) | ✦ | degradê `#4796E4` → `#847ACE` → `#C3677F` |
| Codex (`codex`) | `>_` | `#d4d4d8` |
| Cursor Agent (`cursor-agent`, `agent`) | ◆ | `#a1a1aa` |
| genérico | ❯ | `#5ea8ff` |

Para mudar glifo ou cor, edite só `CLI_LOOK`. A base ANSI do terminal fica em `BASE_THEME`
(`TerminalView.tsx`). Cada painel tem rodapé mono com status, tempo, modelo, ctx, custo/tokens, branch e dependências.
