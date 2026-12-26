---
paths:
  - "ui/**"
---

# Diretrizes de Interface e Palco

- **Dependências**: nunca adicione novas dependências npm sem aprovação explícita.
- **Tokens e Estilos (`ui/src/styles.css`)**:
  - Use tokens oficiais (`--bg`, `--term`, `--text`, `--accent`, `--ok`, `--warn`, `--crit`). Sem inline styles arbitrários.
- **Identidade de CLIs e xterm**:
  - Cores e glifos vivem exclusivamente em `CLI_LOOK` de `ui/src/cli.ts`.
  - O xterm (`TerminalView.tsx`) mantém `BASE_THEME` neutro escuro; apenas cursor e seleção usam a cor do CLI.
- **Breakpoints e Zoom**:
  - Breakpoints sincronizados: altere simultaneamente `styles.css` e `ui/src/breakpoints.ts` (`BP`).
  - Zoom (`zoom.ts`): escala via CSS `zoom` no `<html>`. O xterm compensa com `zoom: 1/z` em `.terminal-inner`. Responsividade usa classes `:where(:root.bp-md/sm/xs)` (evite `@media` de largura sensível a zoom).
- **Contrato de Temas do Palco (`OfficeTheme`)**:
  - Definido no topo de `ui/src/components/office/themes/types.ts`.
  - Cada tema vive em seu arquivo (`office.ts`, `cyberpunk.ts`, `gym.ts`), registrado em `themes/index.ts`, `themes/ids.ts` e sincronizado com `OFFICE_THEMES` em `geppetto_app/settings.py`.
  - Lógica comum isolada em `world.ts`, `simulation.ts` e `building.ts`.
  - Validação obrigatória: `node --test ui/tests/office.test.mjs` e `npm run lint && npm run build` em `ui/`.
